# NeverIdle
> Not affiliated with or endorsed by Roblox Corporation. Running multiple accounts and
> automating joins may break Roblox's Terms of Use. Use it at your own risk.

## Requirements

- Windows 10 or 11 (64-bit)
- Google Chrome or Microsoft Edge for the browser login features

## Download

To download, click on [releases](https://github.com/vsajinu/NeverIdle/releases) and download the latest zip (usually at the top), once it's downloaded extract it onto a folder on your desktop somewhere and then run it.

## Your accounts are stored on your PC

Accounts and settings are saved in **`%LOCALAPPDATA%\NeverIdle\config.json`**, together with your
statistics, activity history and browser profiles. Each account's `.ROBLOSECURITY` cookie works like a password,
so since version 1.0.3 it's **encrypted** with Windows' own data protection (DPAPI): only your Windows user on this
PC can read it. Older configs are encrypted automatically the first time 1.0.3 opens.

- **Still don't share `config.json`** or upload it anywhere. Encryption stops a copied file from working elsewhere, but not malware running on your own PC.
- **Moving to a new PC or Windows user?** The encrypted cookies won't open there. Log those accounts in again (your original file is kept as `config.undecryptable.json`).
- **Don't press "Log Out"** in a browser window this app opened. That signs the account out everywhere, including in this app.

The app only talks to Roblox's own websites. Cookies are never sent anywhere else, and Remote never shows them.

## Features

| Feature | Description |
|:---|:---:|
| Multiple Windows | Run several Roblox windows at once, one account each |
| Auto-Rejoin | Checks every window every few seconds and rejoins the account if it crashed, closed, froze, got disconnected or kicked, sits on the home screen, or never got into a game. If the internet drops, it waits for it to come back |
| Launch Selected | Launches only the accounts you pick, without turning on auto-rejoin |
| Positioning | **Save** records the location, size and stacking order of all matched Roblox windows. After relaunching, wait for the accounts to appear online and choose **Deploy**. Closed accounts keep their saved positions. |
| Online Dots | Shows which accounts are **in game** (green) or **online** (blue), even when auto-rejoin is off |
| Runtime and PID | Shows how long each account's Roblox window has been open and its process ID, even when auto-rejoin is off |
| Game Names | Looks up each account's game and shows it with its server type, e.g. *Bee Swarm Simulator (Private Server)*, on the PC and in Remote |
| Add Accounts | Add an account by logging in normally or by pasting its cookie |
| Browser | Opens Chrome already logged in as the account, with its own profile per account |
| Per-Account Game | Each account can have its own public or private server. In **Edit → Positioning**, choose **Maximized** or **Saved** for launches and rejoins. Saved leaves the window unchanged until you save a layout. |
| FPS Cap | Caps an account's Roblox window at 5, 10, 15, 20, 30, 45 or 60 FPS to save CPU and GPU. Works on windows that are already open, and the window you're using always runs at full speed |
| Kill | Closes the selected accounts' Roblox windows. With every account selected it reads **Kill All** and closes every Roblox window |
| Hide Username/PID | Hides account names and process IDs for screen sharing |
| Activity Log | Every event with its level (SUCCESS, INFO, WARNING, ERROR, RETRY). Search, filter by account or clear it |
| Tray Cleanup | Closes Roblox's leftover background tray processes, but never the one Roblox still needs |
| Information | **Statistics**: session uptime, playtime today, successful and failed rejoins, connection uptime, longest session and average recovery time, overall and per account (kept for 30 days). **Monitor**: live CPU, memory, GPU and disk use of every Roblox window |
| Remote | Watch and control NeverIdle from your phone or another computer, from anywhere, through [neveridle-remote.onrender.com](https://neveridle-remote.onrender.com). Pair a device with a one-time code or QR code; everything is end-to-end encrypted. New devices start as View only; give one Control in Settings |
| Discord | Shows what you're running on your Discord profile (game, how many accounts, how long) with a **Get NeverIdle** button, and can post alerts to a channel through a webhook (disconnects, crashes, freezes, failed rejoins) with an optional ping |
| Start With Windows | Opens NeverIdle when you sign in, and can start rejoining on its own, so it runs unattended after a restart |
| Close Settings | Choose whether the close button minimizes NeverIdle to the tray or exits it |
| Setup Wizard | Walks you through adding accounts and picking startup options on first launch |
| Update Notifications | An **Update** button appears when a new version is released |

## Preview (Version 1.2.2)

![NeverIdle showing eight accounts with usernames hidden and the Positioning menu below Launch Selected](docs/positioning.png)

## Building the installer

See [installer/BUILDING.md](installer/BUILDING.md).

## License

[MIT](LICENSE)
