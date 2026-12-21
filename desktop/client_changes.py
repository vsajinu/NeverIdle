"""Observe Roblox Player changes without sending log lines or local paths to Discord."""

import re
from pathlib import Path


BUILD = r"version-[0-9a-fA-F]{16}"
CHANNEL = re.compile(r"(?:\[FLog::Output\] RobloxChannel has been set to |"
                     r"\[FLog::ClientRunInfo\] The channel is )([a-zA-Z0-9_-]{1,64})\s*$")
LAUNCHER = re.compile(r"Launcher set to: .*?[\\/](" + BUILD + r")[\\/]RobloxPlayerBeta\.exe\s*$", re.I)
VERSION = re.compile(r'version response: \{"version":"(\d{1,10}(?:\.\d{1,10}){3})"')
PLAYERS = re.compile(r"Found (\d{1,6}) processes matching the filename RobloxPlayerBeta\.exe")


class ClientChanges:
    def __init__(self, logs, versions):
        self.logs = logs
        self.versions = versions
        self.positions = {}
        self.files = None
        self.launcher = None

    def log_changes(self, path, state, data):
        notices = []
        installer = path.name.startswith("RobloxPlayerInstaller_")
        for line in data.decode("latin1").splitlines():
            if installer:
                if "[FLog::DesktopInstaller]" not in line:
                    continue
                match = LAUNCHER.search(line)
                if match:
                    build = match[1].lower()
                    if build != self.launcher:
                        notices.append(f"Roblox set the default player to {build}.")
                        self.launcher = build
                count = PLAYERS.search(line)
                if count and int(count[1]):
                    notices.append(f"Roblox installer found {count[1]} open player processes.")
                if "Reporting Installer Failure" in line:
                    notices.append("Roblox installer reported a failure.")
                if "Reporting Installer Start" in line:
                    notices.append("Roblox Player installer started.")
                continue
            match = CHANNEL.search(line)
            if match:
                channel = match[1].lower()
                if channel in ("live", "production"):
                    if state.get("channel") not in (None, "production"):
                        notices.append("Roblox returned to the production channel.")
                    state["channel"] = "production"
                elif channel != state.get("channel"):
                    state["channel"] = channel
                    notices.append(f"Roblox selected a non-production channel ({channel}).")
            if "[FLog::UpdateController]" in line:
                target = VERSION.search(line)
                if target:
                    state["target"] = target[1]
                mode = re.search(r"Update mode is chosen as (FORCE|BACKGROUND|SKIP)\b", line)
                if mode:
                    state["mode"] = mode[1]
                if "updateRequired TRUE" in line:
                    state["required"] = True
        mode = state.get("mode") or ("REQUIRED" if state.get("required") else None)
        if mode and mode != state.get("reported"):
            state["reported"] = mode
            if mode == "FORCE":
                notices.append("Roblox forced a client update.")
            elif mode == "BACKGROUND":
                notices.append("Roblox selected a background update.")
            elif mode == "REQUIRED":
                notices.append("Roblox requires a client update.")
        if notices and state.get("target"):
            notices[-1] += f" Target version {state['target']}."
        return notices

    def scan_logs(self):
        changes = []
        paths = set(self.logs.glob("*_Player_?????_last.log"))
        paths.update(self.logs.glob("RobloxPlayerInstaller_*.log"))
        for path in self.positions.keys() - paths:
            del self.positions[path]
        for path in paths:
            try:
                stat = path.stat()
                state = self.positions.get(path)
                if not state or state["id"] != stat.st_ino or stat.st_size < state["pos"]:
                    # Start at EOF for existing logs, including those of open games.
                    state = self.positions[path] = dict(id=stat.st_ino, pos=stat.st_size if self.files is None else 0)
                if state["pos"] == stat.st_size:
                    continue
                with path.open("rb") as f:
                    f.seek(state["pos"])
                    data = f.read(256 * 1024)
                # Defer an incomplete line until the next write.
                end = data.rfind(b"\n") + 1
                if not end and len(data) == 256 * 1024:
                    state["pos"] += len(data)
                if end:
                    changes.extend(self.log_changes(path, state, data[:end]))
                    state["pos"] += end
            except OSError:
                continue
        return changes

    def scan(self, settings):
        changes = self.scan_logs()
        players = {p: p.parent.name for p in self.versions.glob("version-*/RobloxPlayerBeta.exe")
                   if re.fullmatch(BUILD, p.parent.name)}
        raw = settings.get("roblox_player_path")
        if settings.get("roblox_version") == "custom" and raw:
            custom = Path(raw)
            if custom.is_absolute() and not custom.drive.startswith("\\\\"):
                players.setdefault(custom, "custom player")
        files = {}
        for player, label in players.items():
            stamps = []
            for path in (player, player.with_name("RobloxPlayerBeta.dll")):
                try:
                    stat = path.stat()
                    stamps.append((stat.st_ino, stat.st_size, stat.st_mtime_ns))
                except FileNotFoundError:
                    stamps.append(None)
                except OSError:
                    stamps = None
                    break
            if stamps is None:
                if self.files and player in self.files:
                    files[player] = self.files[player]
                continue
            files[player] = (label, stamps)
            if self.files is None:
                continue
            if player not in self.files:
                if label != "custom player":
                    changes.append(f"New Roblox player detected ({label}).")
                continue
            old = self.files[player][1]
            for name, before, after in zip(("executable", "DLL"), old, stamps):
                if before != after:
                    action = "removed" if after is None else "changed"
                    changes.append(f"Player {name} {action} ({label}).")
        if self.files:
            for path in self.files.keys() - files.keys():
                label = self.files[path][0]
                if label != "custom player":
                    changes.append(f"Roblox player removed ({label}).")
        self.files = files
        return list(dict.fromkeys(changes))
