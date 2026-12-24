## Requirements

- Windows 10 or 11 (64-bit)
- Google Chrome or Microsoft Edge for the browser login features

## Download

[Release notes](docs/CHANGELOG.md) · [Build from source](installer/BUILDING.md)

Open the [latest release](https://github.com/vsajinu/NeverIdle/releases/latest) and download the **NeverIdle-Setup** ZIP under **Assets**. Right-click the ZIP, choose **Extract All**, then run the installer in the extracted folder.

## Your accounts are stored on your PC

Accounts and settings are saved in **`%LOCALAPPDATA%\NeverIdle\config.json`**, together with your
statistics, activity history and browser profiles. Each account's `.ROBLOSECURITY` cookie works like a password,
so since version 1.0.3 it's **encrypted** with Windows' own data protection (DPAPI): only your Windows user on this
PC can read it. Older configs are encrypted automatically the first time 1.0.3 opens.

- **Still don't share `config.json`** or upload it anywhere. Encryption stops a copied file from working elsewhere, but not malware running on your own PC.
- **Moving to a new PC or Windows user?** The encrypted cookies won't open there. Log those accounts in again (your original file is kept as `config.undecryptable.json`).
- **Don't press "Log Out"** in a browser window this app opened. That signs the account out everywhere, including in this app.

**Something went wrong?** The latest warning or error is shown at the bottom of the window. Everything NeverIdle did since it opened is in **`%LOCALAPPDATA%\NeverIdle\activity\session.jsonl`**, and the time before that in `previous.jsonl`. These files contain your Roblox usernames.

The app only talks to Roblox's own websites. Cookies are never sent anywhere else, and Remote never shows them.

## Features

In **Settings → Roblox Version**, choose how NeverIdle starts Roblox for all accounts.

- **Current** pins the installed production build when you select it. NeverIdle remembers the build across restarts. Click **Current** again to refresh it. Before each launch, it also switches Roblox back to its normal version if a Roblox test changed it. This resets one Roblox setting in your Windows registry. If the production build is missing, update Roblox using **Latest** first.
- **Latest** uses the normal Roblox launcher, which can switch builds between launches.
- **Custom** lets you choose a signed `RobloxPlayerBeta.exe` in its complete version folder alongside `RobloxPlayerBeta.dll` and `content`. Click **Custom** again to change the file.

The choice applies to new launches and rejoins. Existing games stay open. Roblox may require a newer client. Remote can switch to a player you've already chosen on the PC.

NeverIdle waits for active Roblox installers before launching. **Current** spaces launches at least eight seconds apart to catch delayed background updates.

When other players are open, NeverIdle checks the account's last recorded game build against the running players. If the builds differ or the check fails, it doesn't launch that account yet. Auto-rejoin checks again every minute, or use **Launch Selected** to recheck it. If an account has no game history, launch it alone first. You can also choose **Launch Anyway** in the warning, but Roblox may update and close your open games.

With **Launch Selected**, NeverIdle retries an installer conflict once, and only when no other players were open. If it detects a forced update or the loss of all previously open players, it stops the remaining launches. Auto-rejoin never turns itself off: it keeps retrying, and waits longer between launches if Roblox keeps closing your games. Roblox can still close windows if an unexpected update has already started.

| Feature | Description |
|:---|:---:|
| Multiple Windows | Run several Roblox windows at once, one account each |
| Auto-Rejoin | Checks every window every few seconds and rejoins the account if it crashed, closed, froze, got disconnected or kicked, sits on the home screen, or never got into a game. If the internet drops, it waits for it to come back |
| Launch Selected | Launches only the accounts you pick, without turning on auto-rejoin. Click an account to pick it, hold **Ctrl** to pick more, or hold **Shift** to pick a range |
| Positioning | **Save** records the location, size and stacking order of all matched Roblox windows. After relaunching, wait for the accounts to appear online and choose **Deploy**. Closed accounts keep their saved positions. |
| Online Dots | Shows which accounts are **in game** (green) or **online** (blue), even when auto-rejoin is off |
| Runtime and PID | Shows how long each account's Roblox window has been open and its process ID, even when auto-rejoin is off |
| Game Names | Looks up each account's game and shows it with its server type, e.g. *Bee Swarm Simulator (Private Server)*, on the PC and in Remote |
| Add Accounts | Add an account by logging in normally or by pasting its cookie |
| Browser | Opens Chrome already logged in as the account, with its own profile per account |
| Per-Account Game | Each account can have its own public or private server. In **Edit → Positioning**, choose **Maximized** or **Saved** for launches and rejoins. Saved leaves the window unchanged until you save a layout. |
| FPS Cap | Caps an account's Roblox window at 5, 10, 15, 20, 30, 45 or 60 FPS to save CPU and GPU. Works on windows that are already open, including the one you're using |
| Kill | Closes the selected accounts' Roblox windows. With every account selected it reads **Kill All** and closes every Roblox window |
| Hide Username/PID | Hides account names and process IDs for screen sharing |
| Tray Cleanup | Closes Roblox's leftover background tray processes, but never the one Roblox still needs |
| Information | **Statistics**: session uptime, playtime today, successful and failed rejoins, connection uptime, longest session and average recovery time, overall and per account (kept for 30 days). **Monitor**: live CPU, memory, GPU and disk use of every Roblox window |
| Remote | Watch and control NeverIdle from your phone or another computer, from anywhere, through [neveridle-remote.onrender.com](https://neveridle-remote.onrender.com). Pair a device with a one-time code or QR code; everything is end-to-end encrypted. New devices get Control automatically. Remove a device in Settings to revoke access |
| Discord | Shows what you're running on your Discord profile (game, how many accounts, how long) with a **Get NeverIdle** button, and can post alerts to a channel through a webhook (disconnects, crashes, freezes, failed rejoins, Roblox updates, and client changes) with an optional ping |
| Start With Windows | Opens NeverIdle when you sign in, and can start rejoining on its own, so it runs unattended after a restart |
| Close Settings | Choose whether the close button minimizes NeverIdle to the tray or exits it |
| Setup Wizard | Walks you through adding accounts and picking startup options on first launch |
| In-app Updates | Click **Update**, then **Install now** to download and verify the installer. NeverIdle restarts and leaves Roblox windows open. |

## Discord client alerts

**Roblox Updated** checks the production version and build ID every five seconds when enabled. **Client Changes** watches local Roblox Player logs and files while NeverIdle is open, even with auto-rejoin off. It reports non-production channels, client switches, forced and background updates, installer activity, launch protection, and changes to player executables or DLLs. File changes alone cannot identify who made them.

**Client Changes** starts with your existing **Roblox Updated** preference. Set a Discord user ID or `&` followed by a role ID for pings. NeverIdle groups nearby events, suppresses identical reports for 90 seconds, and uses the hidden account label when **Hide Username/PID** is on.

## Preview (Version 1.3.0)

![NeverIdle showing eight accounts, six online, with usernames and process IDs hidden](docs/neveridle-1.2.5.png)

## Building the installer

See [installer/BUILDING.md](installer/BUILDING.md).

## License

[MIT](LICENSE)
