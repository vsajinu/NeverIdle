# Update log

## v1.3.1

### Changes

- Clicking an account now selects only that one. Hold **Ctrl** to select more than one, or **Shift** to select a range.

### Fixes

- Fixed auto-rejoin missing a disconnect when a game had run out of memory, usually after a day or more open. The window sat on "Disconnected" while NeverIdle still counted it as in game.
- Fixed NeverIdle freezing or using a lot of memory on **Start** when a Roblox log had grown to several gigabytes.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.3.1/NeverIdle-Setup-1.3.1.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.3.0

### New

- **Launch Anyway** lets you launch accounts that **Launch Selected** skipped. Roblox may update and close your open games if you do.

### Changes

- Auto-rejoin never turns itself off. It stays on until you click **Stop** or **Kill All Instances**, or quit.
- Auto-rejoin checks again every minute when an account fails the build check, and launches it once it's safe. You no longer have to step in.
- If Roblox keeps closing your other games during launches, auto-rejoin waits longer between tries, up to 10 minutes.
- **Launch Selected** skips an account that fails the build check and launches the rest, then lists what it skipped.
- The latest warning or error now shows at the bottom of the window. Click it to dismiss it.
- The activity log now keeps your current and previous sessions, so you can check what happened after a crash or restart.
- Remote pairing codes are now much harder to guess from what the server sees. If you run your own Remote server, update it first.
- Remote stops asking your PC for updates while its tab is hidden, which saves data and battery.

### Fixes

- Fixed auto-rejoin turning off when several Roblox windows closed around the same time.
- Fixed one account in a Roblox test switching your other accounts to the test version, which could force an update and close your open games. **Current** now switches Roblox back to its normal version before each launch.
- Fixed **Rich Discord Presence** taking a while to show or clear on your profile. It now updates as soon as you click the checkbox.
- Fixed accounts staying selected when you click below the last row, elsewhere outside the list, or switch to another app.
- Fixed statuses, Remote and Discord alerts freezing until a restart after a single error, such as a briefly locked settings file.
- Fixed Remote commands and alerts waiting behind a pop-up that nobody at the PC had answered.
- Fixed one account's unexpected error stopping auto-rejoin for every account. That account is now retried, and you're told about it.
- Fixed NeverIdle not opening when Windows can no longer unlock your saved logins, such as after moving to another PC. It now backs up your settings, resets only what can't be unlocked, and tells you what to add again.
- Fixed an expired login showing as a Roblox update risk. It now says the cookie expired.
- Fixed a rare case where NeverIdle could close another program that Windows had given a closed Roblox window's process ID.
- Fixed a way around Remote's limit on pairing attempts.
- Fixed a way to keep PCs from connecting to Remote by filling the server with idle connections.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.3.0/NeverIdle-Setup-1.3.0.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.2.9

### New

- Added a build check before launching another account to help prevent an incompatible Roblox version from closing your other instances.
- Added **Client Changes (Ping)** to Discord settings.
- Get alerts for experimental Roblox channels, client switches, and forced or background updates.
- Get notified when the installer starts or fails, or when Roblox Player files change or disappear.
- Discord can now warn you when a launch is blocked or auto-rejoin stops to protect your other instances.

### Changes

- **Roblox Updated** now detects new builds even when the version number stays the same.
- Roblox update alerts can now ping a Discord role.
- **Client Changes** groups related alerts and skips repeats for 90 seconds.
- Cleaned up spacing and capitalization in Discord settings.
- Moved **Monitor** to the left of **Statistics**.
- Organized the desktop files, docs, and tests into separate folders on GitHub.

### Fixes

- Accounts that fail the build check no longer retry on their own. Click **Launch Selected** to check again.
- Installer conflicts no longer trigger retries while other Roblox instances are open.
- Auto-rejoin and queued launches now stop if Roblox forces an update during a multi-instance launch or if all your previous windows close.
- Added an extra check for windows that close shortly after another account launches.
- Fixed missing alerts when **Launch Selected** opens a different Roblox client than the one you picked.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.2.9/NeverIdle-Setup-1.2.9.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.2.8

### New

- Choose **Current** under **Settings → Roblox Version** to keep using the same installed production build across launches, rejoins, and restarts. Click **Current** again to refresh it.
- Choose **Custom** to pick a Roblox client on your PC. The executable and DLL are verified before launch.
- Once you’ve set up your builds on the PC, you can switch between **Current**, **Latest**, and **Custom** from Remote.

### Changes

- Replaced **Newest** and **Previous** with **Current**, **Latest**, and **Custom**.
- If you used **Previous**, your setting switches to **Latest**, which uses the normal Roblox launcher.
- Removed automatic Roblox version backups.
- Local status checks now run every 150 ms, down from 250 ms.
- **Current** leaves at least 8 seconds between launches to give delayed Roblox updates time to start.
- **Kill All Instances** stops auto-rejoin, cancels queued launches, and closes background and untracked Roblox players too. Roblox Studio stays open.

### Fixes

- Fixed the blue dot getting stuck when Roblox logged your account ID after you joined a game.
- New launches wait for the Roblox installer to finish.
- After an installer conflict, **Launch Selected** and auto-rejoin retry once if your window hasn’t already opened.
- Old installer errors no longer affect later launches.
- Removed the incorrect advice to close every Roblox window after an installer conflict.
- Fixed multi-instance setup when Roblox was already open. Setup retries automatically if it fails.
- Blocked launches that could replace an open game when multi-instance mode is unavailable.
- Fixed players reopening after **Kill All Instances**. You’ll also see a warning if any couldn’t be closed.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.2.8/NeverIdle-Setup-1.2.8.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.2.7

### New

- Install future updates from the app. Click **Update**, then **Install now** to follow the download. The app verifies the installer and restarts while your Roblox windows stay open.

### Changes

- The main window opens while the app checks for running games.
- Starting from source skips unnecessary package installs and builds in the background.
- Click an account to select it and click again to deselect it. You can select multiple accounts without holding Ctrl.
- Double-click to edit an account or drag it to change the launch order.

### Fixes

- Fixed launches waiting for a game window after a Roblox update or repair had already failed.
- The update window no longer jumps in size when the progress bar appears.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.2.7/NeverIdle-Setup-1.2.7.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.2.6

### New

- Local window checks now run every 250 ms so you can spot disconnects and closed games sooner.

### Changes

- Slow internet requests no longer hold up local status checks.
- Discord alerts go out without a fixed delay between messages and still respect Discord’s rate limits.

![Performance comparison](https://raw.githubusercontent.com/vsajinu/NeverIdle/v1.2.6/docs/optimizations-1.2.6.png)

### Fixes

- Fixed duplicate alerts when two checks caught the same disconnect.
- Fixed closed windows briefly showing as online because Roblox was still reporting the old status.
- Fixed missed disconnects when Roblox split an error across two log writes.
- Fixed local builds failing to rebuild on Windows.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.2.6/NeverIdle-Setup-1.2.6.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.2.5

### New

- Added a Windows executable for local source launches so the app has its own name in Task Manager.

### Changes

- Moved the Remote dashboard directly under the header.
- Made account rows and controls more compact on wider screens.

### Fixes

- Fixed layout issues on the Remote page.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.2.5/NeverIdle-Setup-1.2.5.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.2.4

### New

- Select multiple accounts in Remote to launch, toggle, or close them together.
- Adjust FPS caps, window positioning, launch timing, and Discord alerts from Remote.
- Use **Grant Control** to give a previously restricted device access to controls.

### Changes

- Newly paired devices get control access by default. Existing view-only devices keep their permissions.
- Sign-in, cookie entry, and account removal confirmation stay on your PC.

### Fixes

- Remote commands now check device permissions again before running, so a removed device can’t use a queued command.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.2.4/NeverIdle-Setup-1.2.4.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.2.3

### New

- Discord disconnect alerts now include the Roblox error code when one is available.

### Changes

- Removed the activity log from the desktop and Remote dashboards.
- With **Roblox Updated** enabled, new versions are checked every 5 seconds instead of every 10 minutes.
- The **Kill** button now shows how many selected instances you’re about to close.

### Fixes

- Fixed overlapping Remote status requests.
- Roblox update alerts no longer depend on the version backup check.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.2.3/NeverIdle-Setup-1.2.3.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.2.2

### New

- Use **Positioning → Save** to remember window sizes, positions, and stacking order. Click **Deploy** to restore the layout.
- Added **Roblox Updated** to Discord alerts so you can get a ping when a new Roblox build comes out.

### Changes

- Choose **Saved** or **Maximized** for each account.
- Adjusted the Remote dashboard so account columns use the available width.

### Fixes

- Saved positions are applied again after Roblox finishes resizing a window.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.2.2/NeverIdle-Setup-1.2.2.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.2.1

### New

No new features in this release.

### Changes

- Remote now stores browser pairing keys in IndexedDB.
- Saved Remote credentials on your PC now use Windows encryption.

### Fixes

- Tightened checks on the Remote server connection.
- Fixed a browser sign-in issue that could connect to the wrong local browser process.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.2.1/NeverIdle-Setup-1.2.1.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.2.0

### New

- Pair your phone or another computer with **Remote** to check on your games and control accounts from anywhere.
- Open **Information** for account statistics and a live performance monitor.
- Added Discord status and webhook alerts for disconnects, crashes, freezes, and rejoins.
- Set an FPS cap for each account. The window you’re using still runs at full speed.

### Changes

- **Remote** replaces **Phone View**.
- Moved the controls into a side panel and updated the logo.
- Choose **Public Server** or **Private Server** when setting up a game.
- Choose whether closing the window sends the app to the tray or exits it.
- Removed log export and the **Bubbly Look** option.

### Fixes

No separate fixes listed.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.2.0/NeverIdle-Setup-1.2.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.1.1

### New

No new features in this release.

### Changes

- Moved usernames to the front of each row and the **Online** dots to the right.
- Removed the header row and put the server type next to the game name.
- Updated the phone view to match the desktop layout.

### Fixes

No separate fixes listed.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.1.1/NeverIdle-Setup-1.1.1.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.1.0

### New

- Choose **Newest** or **Previous** in **Settings → Roblox Version** to use the same build for all accounts.

### Changes

- Updated the logo and switched to a darker layout with blue selection highlights.
- Cleaned up the account list and activity log.

### Fixes

- Fixed a warning about Roblox’s launch record appearing before the app had tried to open the game.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.1.0/NeverIdle-Setup-1.1.0.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.0.5

### New

- The **PID** column now shows the process ID for each open Roblox window even when auto-rejoin is off.

### Changes

- Removed the remaining cleanup steps for the old FPS cap.

### Fixes

No separate fixes listed.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.0.5/NeverIdle-Setup-1.0.5.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.0.4

### New

No new features in this release.

### Changes

- **Launch Gap** now measures the time from the start of one launch to the start of the next. The minimum is 3 seconds.
- Removed the FPS cap.
- The activity log clears when you quit or start the app. Removed the **Keep Logs** option.

### Fixes

- Fixed old activity entries carrying over after a crash or Windows shutdown.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.0.4/NeverIdle-Setup-1.0.4.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.0.3

### New

- Saved Roblox cookies now use Windows encryption tied to your Windows account and PC.
- Use **New Link** in **Phone View** to replace a shared link. The old link stops working immediately.

### Changes

- Existing cookies are encrypted automatically when you open the app.
- Phone access and permission to control accounts are now separate settings.

### Fixes

- Fixed issues with phone access and added a clearer message when a link is missing its key.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.0.3/NeverIdle-Setup-1.0.3.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.0.2

### New

No new features in this release.

### Changes

- Updated the wording of startup messages, account controls, and session stats.

### Fixes

- Fixed inconsistent capitalization in messages and tooltips.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.0.2/NeverIdle-Setup-1.0.2.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.0.1

### New

No new features in this release.

### Changes

- Local games now get their status updates before accounts that need an online check.

### Fixes

- Fixed accounts still showing as in-game after you closed them with **Kill**.
- Status dots no longer blink off when Roblox’s status service is unavailable.
- Fixed leftover Roblox tray processes piling up after repeated launches.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.0.1/NeverIdle-Setup-1.0.1.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.

## v1.0.0

### New

- Run multiple Roblox accounts at once and pick a public game or private server for each one.
- Click **Start** to rejoin after a crash, freeze, kick, disconnect, or server shutdown.
- Use **Launch Selected** to open specific accounts without turning on auto-rejoin.
- Set up accounts and startup options with the first-run wizard.
- Turn on **Phone View** to check on your games and control accounts from your phone.

### Changes

This was the first public release.

### Fixes

No separate fixes listed.

The installer is unsigned, so Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — [Download the installer ZIP](https://github.com/vsajinu/NeverIdle/releases/download/v1.0.0/NeverIdle-Setup-1.0.0.zip), choose **Extract All**, then run the installer from the extracted folder. If SmartScreen appears, choose **More info → Run anyway** only if you trust the download.
