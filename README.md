# NeverIdle

Roblox multi-account auto rejoiner: a small Windows app that runs several Roblox accounts at once and keeps them in game.

> Not affiliated with or endorsed by Roblox Corporation. Running multiple accounts and
> automating joins may break Roblox's Terms of Use. Use it at your own risk.

**[⤓ Download the latest installer](https://github.com/vsajinu/NeverIdle/releases/latest)** (Windows 10/11)

## Download

To download, click on [releases](https://github.com/vsajinu/NeverIdle/releases) and download the latest zip (usually at the top), once it's downloaded extract it onto a folder on your desktop somewhere and then run it.

## Getting started

The setup wizard walks you through this on first launch.

1. **Add ▾ → Log In With Browser** and log in. Or use **Add with cookie** and paste the account's `.ROBLOSECURITY` cookie.
2. Pick **Public Server** (a place ID or game link) or **Private Server** (the private server link). Then press **Apply**.
3. Press **Start** to keep every enabled account in game. Or select some accounts and press **Launch Selected** to launch just those.

Drag accounts to reorder them. The top one launches first.

**Open this app before Roblox.** It needs to start first for Roblox to allow more than one window.

## Your accounts are stored on your PC

Accounts and settings are saved in **`%LOCALAPPDATA%\NeverIdle\config.json`**, together with your
statistics, activity history and browser profiles. Each account's `.ROBLOSECURITY` cookie works like a password,
so since version 1.0.3 it's **encrypted** with Windows' own data protection (DPAPI): only your Windows user on this
PC can read it. Older configs are encrypted automatically the first time 1.0.3 opens.

- **Still don't share `config.json`** or upload it anywhere. Encryption stops a copied file from working elsewhere, but not malware running on your own PC.
- **Moving to a new PC or Windows user?** The encrypted cookies won't open there. Log those accounts in again (your original file is kept as `config.undecryptable.json`).
- **Don't press "Log Out"** in a browser window this app opened. That signs the account out everywhere, including in this app.

The app only talks to Roblox's own websites. Cookies are never sent anywhere else, and Remote never shows them.

## Requirements

- Windows 10 or 11 (64-bit)
- Google Chrome or Microsoft Edge for the browser login features

## Building the installer

See [BUILDING.md](BUILDING.md).

## License

[MIT](LICENSE)

## Features

| Feature | Description | How to |
|:---|:---:|---:|
| Multiple Windows | Run several Roblox windows at once, one account each | **Open NeverIdle before Roblox** so Roblox allows more than one window |
| Auto-Rejoin | Checks every window every few seconds and rejoins the account if it crashed, closed, froze, got disconnected or kicked, sits on the home screen, or never got into a game. If the internet drops, it waits for it to come back | Press **Start** |
| Launch Selected | Launches only the accounts you pick, without turning on auto-rejoin | Select accounts, then press **Launch Selected** (**Select All** selects every account) |
| Online Dots | Shows which accounts are **in game** (green) or **online** (blue), even when auto-rejoin is off | Always on |
| Runtime and PID | Shows how long each account's Roblox window has been open and its process ID, even when auto-rejoin is off | Always on |
| Game Names | Looks up each account's game and shows it with its server type, e.g. *Bee Swarm Simulator (Private Server)*, on the PC and in Remote | Always on |
| Add Accounts | Add an account by logging in normally or by pasting its cookie | **Add ▾ → Log In With Browser**, or **Add With Cookie** |
| Browser | Opens Chrome already logged in as the account, with its own profile per account | Select an account, then press **Browser** |
| Per-Account Game | Each account can have its own public server or private server, and can launch maximized | Select an account, then press **Edit** |
| FPS Cap | Caps an account's Roblox window at 5, 10, 15, 20 or 30 FPS to save CPU and GPU. Works on windows that are already open, and the window you're using always runs at full speed | Select an account, press **Edit**, then use the **FPS Cap** arrows |
| Kill | Closes the selected accounts' Roblox windows. With every account selected it reads **Kill All** and closes every Roblox window | Select accounts, then press **Kill** |
| Hide Username/PID | Hides account names and process IDs for screen sharing | Tick **Hide Username/PID** |
| Activity Log | Every event with its level (SUCCESS, INFO, WARNING, ERROR, RETRY). Search, filter by account or clear it | The **Activity** panel under the accounts |
| Tray Cleanup | Closes Roblox's leftover background tray processes, but never the one Roblox still needs | Automatic |
| Information | **Statistics**: session uptime, playtime today, successful and failed rejoins, connection uptime, longest session and average recovery time, overall and per account (kept for 30 days). **Monitor**: live CPU, memory, GPU and disk use of every Roblox window | The **chart button**, bottom right |
| Remote | Watch and control NeverIdle from your phone or another computer, from anywhere, through [neveridle-remote.onrender.com](https://neveridle-remote.onrender.com). Pair a device with a one-time code or QR code; everything is end-to-end encrypted. New devices start as View only; give one Control in Settings | **Settings → Remote → Pair Device**, and **Devices** to manage them |
| Discord | Shows what you're running on your Discord profile (game, how many accounts, how long) with a **Get NeverIdle** button, and can post alerts to a channel through a webhook (disconnects, crashes, freezes, failed rejoins) with an optional ping | The **Discord button**, bottom right |
| Start With Windows | Opens NeverIdle when you sign in, and can start rejoining on its own, so it runs unattended after a restart | **Settings → Start With Windows** and **Auto-Rejoin on Startup** |
| Close Settings | Choose whether the close button minimizes NeverIdle to the tray or exits it | **Settings → Close Settings** |
| Setup Wizard | Walks you through adding accounts and picking startup options on first launch | Run it again from **Settings** |
| Update Notifications | An **Update** button appears when a new version is released | Bottom right of the app |

## Preview (Version 1.2.0)

![The app with 8 accounts (usernames hidden)](docs/screenshot-1.2.png)
