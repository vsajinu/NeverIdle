# Roblox Multi-Account Rejoiner

A small Windows app that runs several Roblox accounts at once and keeps them in game.

![The app with 10 accounts, 6 of them in game (usernames hidden)](docs/screenshot.png)

> Not affiliated with or endorsed by Roblox Corporation. Running multiple accounts and
> automating joins may break Roblox's Terms of Use. Use it at your own risk.

## Features

- **Multiple Roblox windows at once**, one account each.
- **Auto-rejoin** (press **Start**). Every few seconds it checks each window and rejoins the account if:
  - the window crashed, closed or froze
  - the account was disconnected or kicked, or the server shut down
  - the window sits on the Roblox home screen instead of a game
  - the window never got into a game

  If the internet drops, it waits for it to come back.
- **Rejoin selected** launches only the selected accounts, without turning on auto-rejoin.
- **Online dots** show which accounts are in game (green) or online (blue), even when auto-rejoin is off.
- **Add accounts by cookie or by logging in.** **Add ▾ → Log in with browser** opens a Chrome window: log in normally and the account is added.
- **Browser** opens Chrome already logged in as the selected account. Each account has its own Chrome profile.
- **Per-account game:** a public game (place ID or link) or a private server link. Each account can also launch maximized.
- **Kill all** closes every Roblox window. **Hide Usernames** is there for screen sharing.
- **Cleans up Roblox's tray icons.** It closes Roblox's leftover background tray processes, but never the one Roblox still needs.
- **Optional phone view** shows statuses and the log on your phone (same Wi-Fi). It's off by default; turn it on in **⚙ Settings**.

## Install

1. Install [Python 3.10 or newer](https://www.python.org/downloads/windows/) for Windows.
   In the installer, tick **"Add python.exe to PATH"**.
2. Download this repository (**Code → Download ZIP**) and unzip it, or `git clone` it.
3. Double-click **`start.vbs`**.
   The first start installs the packages in `requirements.txt` and takes a moment.

Google Chrome (or Microsoft Edge) is needed for the **Browser** and **Log in with browser** features.

## Getting started

1. **Add ▾ → Log in with browser** and log in. Or use **Add with cookie** and paste the account's `.ROBLOSECURITY` cookie.
2. Pick the game: a place ID or game link, or a private server link. Then press **Save**.
3. Press **Start** to keep every enabled account in game. Or select some accounts and press **Rejoin selected** to launch just those.

Drag accounts to reorder them. The top one launches first.

**Open this app before Roblox.** It needs to start first for Roblox to allow more than one window.

## Your accounts are stored on your PC

Accounts and settings are saved in **`config.json`**, next to the app. It contains each account's
`.ROBLOSECURITY` cookie **in plain text**. That cookie works like a password.

- **Never share `config.json`**, and never upload it anywhere. It is listed in `.gitignore` for this reason.
- Anyone with that file can log into your accounts.
- **Don't press "Log Out"** in a browser window this app opened. That signs the account out everywhere, including in this app.

The app only talks to Roblox's own websites. Cookies are never sent anywhere else, and the phone view never shows them.

## Requirements

- Windows 10 or 11
- Python 3.10+ (with Tkinter, which the standard installer includes)
- Packages: `requests`, `psutil`, `websocket-client`, `Pillow` (installed automatically by `start.vbs`)

## License

[MIT](LICENSE)
