"""Open Claude Desktop signed in to a particular account (Linux).

Claude Desktop holds one login per data folder, so each extra account gets its
own folder: Desktop is started with ``XDG_CONFIG_HOME`` pointing at
``~/.local/share/claude-desktop-profiles/<name>``, where everything in
``~/.config`` except Claude's folder is linked in (so git, gh, the browser …
started from Desktop still find their settings). codelight never reads or
writes Desktop's credentials; it only looks up which account a folder belongs
to.

The browser hands a finished login back through a ``claude://`` link, which the
desktop environment always gives to the *default* Desktop. While a new profile
is waiting for its login, codelight points that link at the profile and puts
the previous handler back afterwards.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from typing import Callable

URL_SCHEME = "x-scheme-handler/claude"
STOCK_DESKTOP_FILE = "com.anthropic.Claude.desktop"
LOGIN_DESKTOP_FILE = "codelight-claude-login.desktop"
LOGIN_TIMEOUT = 600.0
POLL_INTERVAL = 1.0


def _run(cmd: list[str]) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=10,
                          check=True).stdout.strip()


class ClaudeDesktop:
    def __init__(
        self,
        *,
        config_home: str = "",
        data_home: str = "",
        run: Callable[[list[str]], str] = _run,
        which: Callable[[str], str | None] = shutil.which,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.config_home = config_home or os.path.expanduser("~/.config")
        data_home = data_home or os.path.expanduser("~/.local/share")
        self.profiles_dir = os.path.join(data_home, "claude-desktop-profiles")
        self.applications_dir = os.path.join(data_home, "applications")
        self.run = run
        self.which = which
        self.sleep = sleep
        self.clock = clock
        self.log = log or (lambda _m: None)
        self._lock = threading.Lock()
        self._login_generation = 0

    def available(self) -> bool:
        return bool(self.which("claude-desktop") and self.which("systemd-run"))

    # ── Which folder belongs to which account ──────────────────────────────

    @staticmethod
    def signed_in_account(config_home: str) -> str:
        """Account uuid a data folder is signed in to, "" when signed out."""
        try:
            with open(os.path.join(config_home, "Claude", "config.json")) as f:
                data = json.load(f)
        except (OSError, ValueError):
            return ""
        if not isinstance(data, dict) or data.get("windowSizeWasSignedIn") is False:
            return ""
        return str(data.get("lastKnownAccountUuid") or "")

    def find_profile(self, account_uuid: str) -> str | None:
        """Config home signed in to this account, the regular one first."""
        if not account_uuid:
            return None
        homes = [self.config_home]
        try:
            homes += [os.path.join(self.profiles_dir, name)
                      for name in sorted(os.listdir(self.profiles_dir))]
        except OSError:
            pass
        return next((home for home in homes
                     if self.signed_in_account(home) == account_uuid), None)

    def _prepare_profile(self, name: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError(f"invalid profile name: {name!r}")
        home = os.path.join(self.profiles_dir, name)
        os.makedirs(home, mode=0o700, exist_ok=True)
        self._link_config(home)
        return home

    def _link_config(self, home: str) -> None:
        for entry in os.listdir(self.config_home):
            link = os.path.join(home, entry)
            if entry != "Claude" and not os.path.lexists(link):
                os.symlink(os.path.join(self.config_home, entry), link)

    # ── Opening ────────────────────────────────────────────────────────────

    def open(self, account_id: str, account_uuid: str,
             activation_token: str = "") -> dict:
        """Open (or focus) the Desktop window of an account, creating a
        signed-out profile for it when it has none."""
        if not self.available():
            return {"ok": False, "outcome": "unsupported",
                    "message": "Claude Desktop is not installed here."}
        home = self.find_profile(account_uuid)
        needs_login = home is None
        if home is None:
            # Nothing signed in to it yet. Use the regular Desktop if that one
            # is unused, so a single account doesn't get a needless profile.
            home = (self.config_home if not self.signed_in_account(self.config_home)
                    else self._prepare_profile(account_id))
        elif home != self.config_home:
            self._link_config(home)
        # Through systemd, so the window isn't part of codelight's own service
        # (and killed with it on restart).
        cmd = ["systemd-run", "--user", "--collect", "--quiet"]
        if home != self.config_home:
            cmd.append(f"--setenv=XDG_CONFIG_HOME={home}")
        if activation_token:
            cmd.append(f"--setenv=XDG_ACTIVATION_TOKEN={activation_token}")
        self.run([*cmd, self.which("claude-desktop") or "claude-desktop"])
        if needs_login and home != self.config_home:
            self._start_login_redirect(home)
        return {"ok": True, "outcome": "login_needed" if needs_login else "opened"}

    # ── Login redirect ─────────────────────────────────────────────────────

    def _handler(self) -> str:
        return self.run(["xdg-mime", "query", "default", URL_SCHEME])

    def _set_handler(self, desktop_file: str) -> None:
        self.run(["xdg-mime", "default", desktop_file, URL_SCHEME])

    def _login_file(self) -> str:
        return os.path.join(self.applications_dir, LOGIN_DESKTOP_FILE)

    def _start_login_redirect(self, home: str) -> None:
        with self._lock:
            self._login_generation += 1
            generation = self._login_generation
        threading.Thread(target=self.redirect_login, args=(home, generation),
                         daemon=True).start()

    def redirect_login(self, home: str, generation: int | None = None) -> bool:
        """Send claude:// links to ``home`` until it is signed in (True) or
        time runs out (False). A newer login takes over from an older one."""
        if generation is None:
            generation = self._login_generation
        exe = self.which("claude-desktop") or "claude-desktop"
        os.makedirs(self.applications_dir, exist_ok=True)
        with self._lock:
            if generation != self._login_generation:
                return False
            with open(self._login_file(), "w") as f:
                f.write("[Desktop Entry]\nType=Application\n"
                        "Name=Claude (signing in)\nNoDisplay=true\n"
                        f'Exec=env "XDG_CONFIG_HOME={home}" "{exe}" %u\n'
                        f"MimeType={URL_SCHEME};\n")
        self.log("[claude-desktop] waiting for login")
        deadline = self.clock() + LOGIN_TIMEOUT
        signed_in = False
        try:
            while self.clock() < deadline:
                if self.signed_in_account(home):
                    signed_in = True
                    break
                with self._lock:
                    if generation != self._login_generation:
                        return False
                    # Desktop claims the link for itself every time it starts,
                    # so keep checking rather than setting it once.
                    if self._handler() != LOGIN_DESKTOP_FILE:
                        self._set_handler(LOGIN_DESKTOP_FILE)
                self.sleep(POLL_INTERVAL)
        except Exception as e:
            self.log(f"[claude-desktop] login redirect failed: {e}")
        finally:
            with self._lock:
                if generation == self._login_generation:
                    self.restore_handler()
        self.log("[claude-desktop] signed in" if signed_in
                 else "[claude-desktop] login not completed")
        return signed_in

    def restore_handler(self) -> None:
        """Give claude:// links back to the regular Desktop. Also run at
        startup, in case codelight stopped in the middle of a login."""
        if not os.path.exists(self._login_file()):
            return
        try:
            if self._handler() == LOGIN_DESKTOP_FILE:
                self._set_handler(STOCK_DESKTOP_FILE)
            os.unlink(self._login_file())
        except Exception as e:
            self.log(f"[claude-desktop] could not restore claude:// links: {e}")
