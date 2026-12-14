from __future__ import annotations

import asyncio
import json
import threading
import secrets
import sys
from collections.abc import Callable
from datetime import datetime
from typing import Any

from codelight_core import auth as auth_core
from codelight_core import dbus_service


JsonDict = dict[str, Any]
LogCallback = Callable[[str], None]
StatusSnapshotCallback = Callable[[], JsonDict]
OverallStatusCallback = Callable[[], tuple[int, str, dict[str, str], str]]
PendingPayloadsCallback = Callable[[], list[JsonDict]]
ConversationPayloadCallback = Callable[[], JsonDict | None]
SimpleCallback = Callable[[], None]
PermissionResponseCallback = Callable[[str, str, str], bool]
QuestionResponseCallback = Callable[[str, Any, str], bool]
ExtendCallback = Callable[[str], bool]
AnnounceCallback = Callable[[list[str]], bool]
SessionResetCallback = Callable[[str, str], JsonDict]


class CodelightWebsocketHub:
    """Owns WebSocket clients, subscription sets, and the D-Bus bridge."""

    def __init__(
        self,
        *,
        websockets_module,
        shutdown,
        remote_permissions: Callable[[], bool],
        remote_questions: Callable[[], bool],
        client_config: Callable[[str], JsonDict],
        status_snapshot: StatusSnapshotCallback,
        overall_status: OverallStatusCallback,
        pending_payloads: PendingPayloadsCallback,
        conversation_payload: ConversationPayloadCallback,
        conversation_payload_for: Callable[[str], JsonDict | None],
        notify_conversation_changed: SimpleCallback,
        note_question_client_gone: SimpleCallback,
        respond_permission: PermissionResponseCallback,
        respond_question: QuestionResponseCallback,
        consume_session_reset: SessionResetCallback,
        set_budget: Callable[[str, object, str], JsonDict],
        send_prompt: Callable[[str, str, str, str], JsonDict],
        extend_request: ExtendCallback,
        announce_gnome: AnnounceCallback,
        log: LogCallback,
        verbose_log: LogCallback,
        switch_account: Callable[[str, object, str], JsonDict] | None = None,
        open_desktop: Callable[[str, str, str], JsonDict] | None = None,
    ):
        self._websockets = websockets_module
        self._shutdown = shutdown
        self._remote_permissions = remote_permissions
        self._remote_questions = remote_questions
        self._client_config = client_config
        self._status_snapshot = status_snapshot
        self._overall_status = overall_status
        self._pending_payloads = pending_payloads
        self._conversation_payload = conversation_payload
        self._conversation_payload_for = conversation_payload_for
        self._notify_conversation_changed = notify_conversation_changed
        self._note_question_client_gone = note_question_client_gone
        self._respond_permission = respond_permission
        self._respond_question = respond_question
        self._consume_session_reset = consume_session_reset
        self._set_budget = set_budget
        self._send_prompt = send_prompt
        self._switch_account = switch_account
        self._open_desktop = open_desktop
        self._extend_request = extend_request
        self._announce_gnome = announce_gnome
        self._log = log
        self._verbose_log = verbose_log

        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set = set()
        self.permission_clients: set = set()
        self.conversation_clients: set = set()
        self.question_clients: set = set()
        self.dbus_iface: object | None = None
        self.last_status = "idle"

    def client_count(self) -> int:
        return len(self.clients)

    def dbus_exported(self) -> bool:
        return self.dbus_iface is not None

    def has_conversation_clients(self) -> bool:
        return bool(self.conversation_clients)

    def has_question_clients(self) -> bool:
        return bool(self.question_clients)

    def broadcast_status(self, payload: JsonDict) -> None:
        self.last_status = str(payload.get("status", self.last_status))
        if self.loop is None:
            return
        msg = json.dumps(payload)

        async def _send_all() -> None:
            if self.clients:
                await asyncio.gather(
                    *[client.send(msg) for client in list(self.clients)],
                    return_exceptions=True,
                )
            self._emit_dbus("StatusChanged", msg)

        asyncio.run_coroutine_threadsafe(_send_all(), self.loop)

    def broadcast_remote(self, payload: JsonDict, dbus_signal: str) -> None:
        if self.loop is None:
            return
        msg = json.dumps(payload)

        async def _send() -> None:
            if self.permission_clients:
                await asyncio.gather(
                    *[client.send(msg) for client in list(self.permission_clients)],
                    return_exceptions=True,
                )
            self._emit_dbus(dbus_signal, msg)

        asyncio.run_coroutine_threadsafe(_send(), self.loop)

    def broadcast_conversation(self) -> None:
        if self.loop is None or not self.conversation_clients:
            return
        payload = self._conversation_payload()
        if payload is None:
            return
        msg = json.dumps(payload)

        async def _send() -> None:
            targets = [
                client for client in list(self.conversation_clients)
                if client in self.clients
            ]
            if targets:
                await asyncio.gather(
                    *[client.send(msg) for client in targets],
                    return_exceptions=True,
                )

        asyncio.run_coroutine_threadsafe(_send(), self.loop)

    def run(self, *, port: int, secret: str) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._serve(port=port, secret=secret))
        except Exception as e:
            print(f"[ws] server error: {e}", file=sys.stderr)
        finally:
            self.loop.close()
            self.loop = None

    async def _serve(self, *, port: int, secret: str) -> None:
        self.dbus_iface = await dbus_service.export(
            status_snapshot=self._status_snapshot,
            client_config=self._client_config,
            respond_permission=lambda request_id, decision: self._respond_permission(
                request_id, decision, "gnome"),
            respond_question=lambda request_id, answers: self._respond_question(
                request_id, answers, "gnome"),
            extend_request=self._extend_request,
            announce=self._announce_gnome,
            switch_account=self._switch_account_from_dbus,
            open_desktop=self._open_desktop_from_dbus,
            log=self._log,
        )

        async with self._websockets.serve(
            lambda ws, *args: self._handle_client(ws, secret, *args),
            "0.0.0.0",
            port,
        ):
            self._verbose_log(f"[ws] listening on :{port}")
            while not self._shutdown.is_set():
                await asyncio.sleep(2)
                if not self.clients and self.dbus_iface is None:
                    continue
                _, current_status, _, _ = self._overall_status()
                if current_status != self.last_status:
                    self.last_status = current_status
                    payload = self._status_snapshot()
                    msg = json.dumps(payload)
                    self._log(f"[ws] timeout → {current_status}")
                    if self.clients:
                        await asyncio.gather(
                            *[client.send(msg) for client in list(self.clients)],
                            return_exceptions=True,
                        )
                    self._emit_dbus("StatusChanged", msg)

    async def _handle_client(self, ws, secret: str, *_) -> None:
        if secret and not await self._authenticate(ws, secret):
            return

        self.clients.add(ws)
        self._log(f"[ws] client connected ({len(self.clients)} total)")
        try:
            await ws.send(json.dumps(self._status_snapshot()))

            client_name = "ws"
            try:
                async for raw in ws:
                    try:
                        message = json.loads(raw)
                    except Exception:
                        continue
                    client_name = await self._handle_client_message(
                        ws, message, client_name)
            except Exception as e:
                import traceback
                print(f"[ws] client loop error: {e!r}", file=sys.stderr, flush=True)
                traceback.print_exc(file=sys.stderr)
        finally:
            self.clients.discard(ws)
            self.permission_clients.discard(ws)
            self.conversation_clients.discard(ws)
            if ws in self.question_clients:
                self._note_question_client_gone()
            self.question_clients.discard(ws)
            self._log(f"[ws] client disconnected ({len(self.clients)} remaining)")

    async def _authenticate(self, ws, secret: str) -> bool:
        invalid_proof = False
        try:
            nonce = secrets.token_hex(16)
            await ws.send(json.dumps({"type": "challenge", "nonce": nonce}))
            raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
            data = json.loads(raw)
            if auth_core.valid_auth_response(data, secret, nonce):
                return True
            invalid_proof = True
            self._log(f"[ws] auth failed from {ws.remote_address}")
        except Exception:
            self._log(f"[ws] auth error from {ws.remote_address}")

        if invalid_proof:
            try:
                await ws.send(json.dumps({
                    "error": "unauthorized",
                    "message": "Wrong password",
                }))
            except Exception:
                pass
            await ws.close(1008, "Unauthorized")
        else:
            # A reconnecting ESP8266 may miss the 5s challenge window while the
            # companion restarts or the screen is in a throttled sleep-probe
            # loop. Do not send the sticky "wrong password" frame for those
            # transient failures; just close and let the client retry.
            await ws.close(1011, "Authentication timeout")
        return False

    async def _handle_client_message(
        self,
        ws,
        message: JsonDict,
        client_name: str,
    ) -> str:
        message_type = message.get("type")
        if message_type == "subscribe":
            return await self._handle_subscribe(ws, message, client_name)

        if message_type == "permission_response":
            request_id = str(message.get("id", ""))
            decision = str(message.get("decision", ""))
            if self._respond_permission(request_id, decision, client_name):
                self._log(f"[perm] {decision} by {client_name}")
            return client_name

        if message_type == "question_response":
            request_id = str(message.get("id", ""))
            answers = message.get("answers")
            if self._respond_question(request_id, answers, client_name):
                self._log(f"[question] answered by {client_name}")
            return client_name

        if message_type == "session_reset_request":
            request_id = str(message.get("id") or "")
            agent_id = str(message.get("agent_id") or "")
            print(f"[ws] session_reset_request agent_id={agent_id!r} "
                  f"id={request_id!r}", file=sys.stderr, flush=True)
            result = self._consume_session_reset(agent_id, request_id)
            print(f"[ws] session_reset_result agent_id={agent_id!r} "
                  f"id={request_id!r} ok={bool(result.get('ok'))} "
                  f"outcome={result.get('outcome')!r}",
                  file=sys.stderr, flush=True)
            await ws.send(json.dumps(result))
            return client_name

        if message_type == "set_budget_request":
            request_id = str(message.get("id") or "")
            agent_id = str(message.get("agent_id") or "")
            result = self._set_budget(
                agent_id, message.get("budget"), request_id)
            await ws.send(json.dumps(result))
            return client_name

        if message_type == "switch_account_request":
            request_id = str(message.get("id") or "")
            agent_id = str(message.get("agent_id") or "")
            if self._switch_account is None:
                result = {"type": "switch_account_result", "id": request_id,
                          "agent_id": agent_id, "ok": False,
                          "outcome": "unsupported"}
            else:
                # Blocking (file swap + token refresh + usage fetch): keep it
                # off the event loop.
                result = await asyncio.to_thread(
                    self._switch_account, agent_id,
                    message.get("account_id"), request_id)
            await ws.send(json.dumps(result))
            return client_name

        if message_type == "send_prompt_request":
            request_id = str(message.get("id") or "")
            agent_id = str(message.get("agent_id") or "")
            result = self._send_prompt(
                agent_id, str(message.get("text") or ""),
                str(message.get("session_id") or ""), request_id)
            await ws.send(json.dumps(result))
            return client_name

        if message_type == "get_conversation":
            # A client asks for a specific agent's latest conversation (e.g.
            # tapping an agent that isn't the active one). Reply only to them.
            if "conversation" in self.conversation_clients_features(ws):
                payload = self._conversation_payload_for(
                    str(message.get("agent_id") or ""))
                if payload is not None:
                    # Mark as a reply to an explicit request so the client
                    # caches it without treating that agent as newly active.
                    await ws.send(json.dumps({**payload, "requested": True}))
            return client_name

        if message_type == "extend":
            self._extend_request(str(message.get("id", "")))

        return client_name

    def _switch_account_from_dbus(self, agent_id: str, account_id: str) -> bool:
        return self._run_for_dbus(
            self._switch_account, (agent_id, account_id, ""), "AccountSwitched")

    def _open_desktop_from_dbus(self, agent_id: str, account_id: str,
                                activation_token: str) -> bool:
        return self._run_for_dbus(
            self._open_desktop, (agent_id, account_id, activation_token),
            "DesktopOpened")

    def _run_for_dbus(self, action, args: tuple, signal_name: str) -> bool:
        """Start a slow action in the background and report its outcome with a
        signal (a D-Bus method must not block the shared event loop)."""
        loop = self.loop
        if action is None or loop is None:
            return False

        def run() -> None:
            result = action(*args)
            loop.call_soon_threadsafe(
                self._emit_dbus, signal_name, json.dumps(result))

        threading.Thread(target=run, daemon=True).start()
        return True

    def conversation_clients_features(self, ws) -> set:
        return {"conversation"} if ws in self.conversation_clients else set()

    def _config_message(self, client: str) -> JsonDict:
        utc_offset = int(datetime.now().astimezone().utcoffset().total_seconds())
        return {
            "type": "config",
            "utc_offset": utc_offset,
            "remote_control": self._remote_permissions(),
            **self._client_config(client),
        }

    async def _handle_subscribe(
        self,
        ws,
        message: JsonDict,
        client_name: str,
    ) -> str:
        client_name = str(message.get("client") or "ws")
        features = message.get("features") or []

        # Config is tailored to the client type (e.g. the screen gets bitmap
        # logos), so it is sent in reply to the subscribe hello, not on connect.
        await ws.send(json.dumps(self._config_message(client_name)))

        wants_remote = (
            ("permissions" in features and self._remote_permissions())
            or ("questions" in features and self._remote_questions())
        )
        if wants_remote:
            self.permission_clients.add(ws)
            if "questions" in features and self._remote_questions():
                self.question_clients.add(ws)
            self._log(f"[ws] remote-control subscriber: {client_name}")
            for payload in self._pending_payloads():
                await ws.send(json.dumps(payload))

        if "conversation" in features and self._remote_permissions():
            self.conversation_clients.add(ws)
            self._log(f"[ws] conversation subscriber: {client_name}")
            snapshot = self._conversation_payload()
            if snapshot is not None:
                await ws.send(json.dumps(snapshot))
            self._notify_conversation_changed()

        return client_name

    def _emit_dbus(self, signal_name: str, message: str) -> None:
        if self.dbus_iface is None:
            return
        try:
            getattr(self.dbus_iface, signal_name)(message)
        except Exception:
            pass
