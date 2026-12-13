# NeverIdle

Roblox multi-account auto rejoiner: a small Windows app that runs several Roblox accounts at once and keeps them in game.

> Not affiliated with or endorsed by Roblox Corporation. Running multiple accounts and
> automating joins may break Roblox's Terms of Use. Use it at your own risk.

**[⤓ Download the latest installer](https://github.com/vsajinu/NeverIdle/releases/latest)** (Windows 10/11, no Python needed)

## Features

- **Multiple Roblox windows at once**, one account each.
- **Auto-rejoin** (press **Start**). Every few seconds it checks each window and rejoins the account if:
  - the window crashed, closed or froze
  - the account was disconnected or kicked, or the server shut down
  - the window sits on the Roblox home screen instead of a game
  - the window never got into a game

  If the internet drops, it waits for it to come back.
- **Launch Selected** launches only the selected accounts, without turning on auto-rejoin. **Select All** selects every account.
- **Online dots** show which accounts are in game (green) or online (blue), even when auto-rejoin is off.
- **Game names** are looked up and shown next to each account, with **Public** or **Private**.
- **Activity log** with a level on every line (SUCCESS, INFO, WARNING, ERROR, RETRY). Search past events, filter by account or show errors only, right-click to copy a line, export a sanitized copy (usernames and private details removed) and collapse the panel. Old days are deleted automatically (**⚙ Settings → Keep logs**). The bottom line says **Idle** or **LIVE**.
- **Add accounts by cookie or by logging in.** **Add ▾ → Log in with browser** opens a Chrome window: log in normally and the account is added.
- **Browser** opens Chrome already logged in as the selected account. Each account has its own Chrome profile.
- **Per-account game:** a public game (place ID or link) or a private server link. Each account can also launch maximized.
- **Per-account FPS cap.** Set it in **Edit** (leave it blank for no cap). See [FPS cap](#fps-cap) below.
- **Kill** closes the selected accounts' Roblox windows. With every account selected it reads **Kill All** and closes every Roblox window. **Hide Usernames** is there for screen sharing.
- **Cleans up Roblox's tray icons.** It closes Roblox's leftover background tray processes, but never the one Roblox still needs.
- **Statistics** (chart button, bottom right, next to the gear): current session uptime, total playtime today, successful and failed rejoins, connection uptime, last disconnect, longest uninterrupted session and average recovery time, overall and per account. Saved on your PC for 30 days.
- **⚙ Settings** (gear, bottom right) holds the check interval, the gap between launches, the rounded "bubbly" look, the phone view, **Start With Windows**, **Start Rejoining When NeverIdle Opens** (so it runs unattended after a restart) and the setup wizard.
- **Setup wizard** on first launch: add your accounts and pick the startup options. Run it again from **⚙ Settings**.
- **Update notifications:** when a new version is released, an **Update** button appears in the bottom right.
- **Optional phone view** shows statuses and the log on your phone, and can start/stop auto-rejoin and rejoin, enable or close accounts: on the same Wi-Fi, or from anywhere with [Tailscale](https://tailscale.com/) installed on both the PC and the phone. It's off by default; turn it on in **⚙ Settings**.

## Install

1. Download **`NeverIdle-Setup-<version>.zip`** from the [latest release](https://github.com/vsajinu/NeverIdle/releases/latest).
2. Unzip it (right-click → **Extract All**) and run **`NeverIdle-Setup-<version>.exe`**. It installs for your Windows user only (no admin prompt) and adds NeverIdle to the Start menu.
   Windows SmartScreen may say it "protected your PC" because the installer isn't code-signed:
   click **More info → Run anyway**.
3. NeverIdle opens with a short setup wizard.

To uninstall, use **Settings → Apps** in Windows. It asks whether to keep your accounts and history.

Google Chrome (or Microsoft Edge) is needed for the **Browser** and **Log In With Browser** features.

### Run from source instead

1. Install [Python 3.10 or newer](https://www.python.org/downloads/windows/) for Windows.
   In the installer, tick **"Add python.exe to PATH"**.
2. Download this repository (**Code → Download ZIP**) and unzip it, or `git clone` it.
3. Double-click **`start.vbs`**.
   The first start installs the packages in `requirements.txt` and takes a moment.

## Getting started

The setup wizard walks you through this on first launch.

1. **Add ▾ → Log In With Browser** and log in. Or use **Add with cookie** and paste the account's `.ROBLOSECURITY` cookie.
2. Pick the game: a place ID or game link, or a private server link. Then press **Save**.
3. Press **Start** to keep every enabled account in game. Or select some accounts and press **Launch Selected** to launch just those.

Drag accounts to reorder them. The top one launches first.

**Open this app before Roblox.** It needs to start first for Roblox to allow more than one window.

## FPS cap

Roblox has no FPS setting for a single window: every client reads the same settings when it
starts. So just before an account launches, the app writes that account's cap into Roblox's
**Maximum Frame Rate** setting and the `DFIntTaskSchedulerTargetFps` fast flag. Accounts are
launched one at a time, so each window starts with its own cap. Your own frame rate setting is
saved and put back when an account with no cap launches.

- Sometimes Roblox hands a launch to a background process that started earlier. That window can
  keep the cap it started with. **Kill All** and launch again to fix it.
- Roblox now limits which fast flags it accepts, so the flag may be ignored. The cap then comes
  only from the in-game setting, which reliably works for its own values (such as 30, 60 or 144).

## Your accounts are stored on your PC

Accounts and settings are saved in **`%LOCALAPPDATA%\NeverIdle\config.json`**, together with your
statistics, activity history and browser profiles. (Older versions kept `config.json` next to the app;
it's moved there automatically.) It contains each account's `.ROBLOSECURITY` cookie **in plain text**.
That cookie works like a password.

- **Never share `config.json`**, and never upload it anywhere. It is listed in `.gitignore` for this reason.
- Anyone with that file can log into your accounts.
- **Don't press "Log Out"** in a browser window this app opened. That signs the account out everywhere, including in this app.

The app only talks to Roblox's own websites. Cookies are never sent anywhere else, and the phone view never shows them.

## Requirements

- Windows 10 or 11 (64-bit)
- From source only: Python 3.10+ (with Tkinter, which the standard installer includes) and the packages
  `requests`, `psutil`, `websocket-client`, `Pillow` (installed automatically by `start.vbs`)

## License

[MIT](LICENSE)

## Preview (Version 1.0.1)

![The app with 8 accounts, all of them in game (usernames hidden)](docs/screenshot.png)
