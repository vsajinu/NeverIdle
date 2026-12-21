# NeverIdle update log

## NeverIdle v1.2.9

### New

- NeverIdle checks an account’s last recorded Roblox build before launching it alongside other players. If the builds differ or the check fails, it pauses that account to protect open games.
- Added **Client Changes (Ping)** to Discord alerts for experimental channels, player switches, and forced or background updates.
- **Client Changes** also reports installer activity, failed installations, and changes to Roblox Player executables and DLLs.
- Discord can now notify you when NeverIdle blocks a launch or stops auto-rejoin to protect other instances.

### Changes

- **Roblox Updated** now detects production build changes even when the version number stays the same.
- Roblox update alerts now support Discord role pings.
- **Client Changes** groups related alerts and suppresses identical reports for 90 seconds.
- Updated spacing and capitalization in Discord settings.
- Moved **Monitor** to the left of **Statistics**.
- Grouped desktop files, documentation, and tests into dedicated folders in the repository.

### Fixes

- Stopped automatic retries for accounts paused by the build check. Use **Launch Selected** to recheck an account.
- Prevented installer conflict retries when other Roblox players are open.
- NeverIdle stops the launch queue and auto-rejoin if it detects a forced update or the loss of all previously open players during a multi-instance launch.
- Added a follow-up check for delayed shutdowns after a new window appears.
- Fixed **Launch Selected** missing alerts when Roblox redirects a launch to a different player.

The installer has no Authenticode signature yet. Windows SmartScreen may warn.

**Windows 10 1809 or later, or Windows 11, x64** — Download `NeverIdle-Setup-1.2.9.zip`, extract it, and run `NeverIdle-Setup-1.2.9.exe`. If Windows SmartScreen warns on first run, click **More info → Run anyway** only if you trust the download.

## NeverIdle v1.2.8

### New

- **Current** in **Settings → Roblox Version** saves the installed production build for all launches and rejoins, even after restarting NeverIdle.
- Select **Current** again to refresh the saved build.
- **Custom** lets you choose a local Roblox client in Settings.
- NeverIdle verifies the selected Roblox executable and DLL before launching accounts.
- Remote supports switching between **Current**, **Latest**, and **Custom** after you set up the saved builds on your PC.

### Changes

- Replaced **Newest** and **Previous** with **Current**, **Latest**, and **Custom**.
- Existing **Previous** settings switch to **Latest**, which uses the normal Roblox launcher.
- Removed automatic Roblox version backups.
- Reduced the local status check interval from 250 ms to 150 ms.
- **Current** spaces launches at least 8 seconds apart to allow for delayed Roblox updates.
- **Kill All Instances** closes Roblox Player processes across the PC, including background and untracked instances. Roblox Studio stays open.
- **Kill All Instances** cancels pending launches and stops auto-rejoin.

### Fixes

- Fixed the blue status dot staying on after an account joined a game.
- Fixed missed joins when Roblox logged the account ID after the game started.
- NeverIdle waits for active Roblox installers to finish before launching another account.
- **Launch Selected** and auto-rejoin retry once after an installer conflict if the account's window hasn't already opened.
- Fixed old installer errors affecting later launches.
- Fixed incorrect advice to close every Roblox window after an installer conflict.
- Fixed multi-instance setup when Roblox was already running.
- Added automatic retries when multi-instance setup fails.
- Blocked launches that could replace existing Roblox windows when multi-instance mode is unavailable.
- Fixed instances reopening after **Kill All Instances**.
- Added warnings when Roblox processes cannot be closed.

The installer has no Authenticode signature yet. Windows SmartScreen may warn.

**Windows 10 1809 or later, or Windows 11, x64** — Download `NeverIdle-Setup-1.2.8.zip`, extract it, and run `NeverIdle-Setup-1.2.8.exe`. If Windows SmartScreen warns on first run, click **More info → Run anyway** only if you trust the download.

## v1.2.7

### New

- Install future updates from NeverIdle. Click **Update**, then **Install now** to see download progress. NeverIdle verifies the download and restarts after installation. Roblox windows stay open.

### Changes

- NeverIdle opens while it scans for Roblox windows. The source launcher skips unnecessary package installs and runs rebuilds in the background.
- Click an account to select it and click again to deselect it. Select multiple accounts without Ctrl. Double-click to edit or drag to reorder.

### Fixes

- NeverIdle stops waiting for a game window when it detects that a Roblox update or repair failed.
- The update popup stays the same size when the progress bar appears.

---

The installer has no Authenticode signature yet. Windows SmartScreen may show a warning.

**Windows 10 version 1809 or later, or Windows 11 (x64)** — Download [NeverIdle-Setup-1.2.7.zip](https://github.com/vsajinu/NeverIdle/releases/download/v1.2.7/NeverIdle-Setup-1.2.7.zip). Right-click the ZIP, choose **Extract All**, then run `NeverIdle-Setup-1.2.7.exe` from the extracted folder. If SmartScreen warns on first run, select **More info**. Choose **Run anyway** only if you trust the download.

Users on v1.2.6 or earlier need to install v1.2.7 manually to enable future in-app updates.
