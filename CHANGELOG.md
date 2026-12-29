# Changelog

The section for a version becomes the "What's new" part of its GitHub release.
Add it before tagging.

## Unreleased

**New**

- **Pass an account switch on to other machines.** The new `agents.claude.on_account_switch` setting runs a command of your choice after you switch Claude accounts in codelight, for example `ssh` to a server that uses the same accounts. See [companion/AGENTS.md](https://github.com/henrikekblad/codelight/blob/master/companion/AGENTS.md#claude-agentsclaude).

**Fixed**

- Both Claude accounts could show the same limits after Claude Desktop had been opened with the other account.

## 1.8.8

**New**

- **Limits for all your Claude accounts at once.** GNOME, KDE, Android, VS Code and the terminal dashboard show usage for every saved account, not only the active one.
- **Open Claude Desktop per account (Linux).** A *Desktop* button in GNOME and KDE opens Claude Desktop signed in to that account, so two accounts can run side by side. The first time, you sign in once in the new window.
- **Account switching in KDE.** The Plasma widget shows the account name and can switch between accounts.

**Fixed**

- Android no longer shows the "Session limits reset" message every time you open Status.

**KDE testers wanted**

The new KDE controls have been tested in a standalone window on Plasma 6.8, but not yet in a real panel, system tray, or desktop. If you run KDE, please [try the widget](https://github.com/henrikekblad/codelight/blob/v1.8.8/kde-plasma/README.md) and [tell us how it works](https://github.com/henrikekblad/codelight/issues).

## 1.8.7

- Fixed the companion using a full CPU core, and growing in memory, when running against OpenCode 2.4.
- Added support for the password of OpenCode's service mode.

## 1.8.6

- Switch between Claude accounts, such as work and private, from GNOME, Android and VS Code.
- Agents and accounts unused for 30 days are hidden.

## 1.8.5

- Fixed Claude usage limits no longer showing.
