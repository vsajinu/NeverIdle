"""
NeverIdle - Roblox multi-account auto rejoiner (Windows desktop app)

- Add accounts by cookie, give each one its own game:
    * public game (place ID or game link), or
    * private server (paste the private server link or share link)
- Start: launches every enabled account, one at a time
- Every 30 seconds (adjustable) checks each window and rejoins that account if:
    * the window crashed or closed
    * the log shows a disconnect, kick, server shutdown or any Roblox error code
    * the window has been frozen ("Not Responding") for two checks in a row
    * the client is sitting in the Roblox app (home page) instead of a game,
      or never got into the game after launching
- If the internet is down, waits for it to come back before rejoining
- Lets several Roblox windows run at once (open this app BEFORE Roblox)

Settings and accounts are saved to %LOCALAPPDATA%\\NeverIdle\\config.json.
"""

import hashlib
import os
import subprocess
import sys
import uuid
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)  # running as the installed NeverIdle.exe
HERE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
_LOCAL = Path(os.environ.get("LOCALAPPDATA", str(HERE)))
DATA_DIR = _LOCAL / "NeverIdle"               # accounts, stats, logs, browser profiles


BUILT_EXE = Path("dist", "NeverIdle", "NeverIdle.exe")  # inside a cached build's folder


def local_executable(build_if_missing=True):
    """Reuse a completed build or build beside it, never over a running executable."""
    build = HERE.parent / "installer" / "build.ps1"
    dependencies = [Path(__file__), HERE / "client_changes.py", build, HERE / "requirements.txt", HERE / "logo.ico",
                    HERE / "logo-icon.png"]
    fingerprint = hashlib.sha256(sys.version.encode())
    for path in dependencies:
        fingerprint.update(hashlib.sha256(path.read_bytes()).digest())
    prefix = fingerprint.hexdigest()[:16]
    cache = DATA_DIR / "builds"
    for folder in cache.glob(prefix + "*"):
        if (folder / "ready").is_file() and (folder / BUILT_EXE).is_file():
            return folder / BUILT_EXE

    if not build_if_missing:
        return None

    folder = cache / (prefix + uuid.uuid4().hex[:16])
    folder.mkdir(parents=True)
    python = Path(sys.executable).with_name("python.exe")
    with (folder / "build.log").open("wb") as log:
        subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(build), "-LocalApp", "-PythonExe", str(python),
                        "-BuildId", folder.name], stdout=log, stderr=subprocess.STDOUT,
                       cwd=HERE, creationflags=subprocess.CREATE_NO_WINDOW, check=True)
    if not (folder / BUILT_EXE).is_file():
        raise FileNotFoundError(folder / BUILT_EXE)
    (folder / "ready").touch()
    return folder / BUILT_EXE


def remove_old_builds(keep=2):
    """Each source change makes a new cached build. Keep the newest few. Windows won't delete
    a program that's running, so the exe goes first and its folder only if that worked."""
    import shutil
    ready, rest = [], []
    for folder in (DATA_DIR / "builds").iterdir():
        if not re.fullmatch(r"[a-f0-9]{32}", folder.name):
            continue
        if (folder / "ready").is_file() and (folder / BUILT_EXE).is_file():
            ready.append(folder)
        elif time.time() - folder.stat().st_mtime > 86400:  # failed, not still being built
            rest.append(folder)
    ready.sort(key=lambda f: (f / "ready").stat().st_mtime, reverse=True)
    for folder in ready[keep:] + rest:
        try:
            (folder / BUILT_EXE).unlink(missing_ok=True)
            shutil.rmtree(folder)
        except OSError:
            pass


def launch_local_app():
    try:
        exe = local_executable(build_if_missing=False)
        if not exe:
            return False
        args = [arg for arg in sys.argv[1:] if arg != "--ensure-packages"]
        subprocess.Popen([str(exe), *args], cwd=HERE, env=dict(
            os.environ, NEVERIDLE_SOURCE=str(Path(__file__).resolve()), NEVERIDLE_PYTHON=sys.executable))
        return True
    except (OSError, subprocess.CalledProcessError):
        # Continue into the regular Python entry point if packaging is unavailable.
        return False


def prepare_local_app():
    """Package a changed checkout for the next launch, off the UI thread."""
    try:
        local_executable()
        remove_old_builds()
    except (OSError, subprocess.CalledProcessError):
        pass  # This session is already running from source.


def ensure_packages():
    """Only start pip for a source launch that needs dependency changes."""
    from importlib.metadata import PackageNotFoundError, version
    requirements = HERE / "requirements.txt"
    for line in requirements.read_text(encoding="utf-8").splitlines():
        pin, _, marker = line.partition(";")
        if not pin.strip() or pin.startswith("#"):
            continue
        if marker.strip() == 'python_version < "3.13"':
            if sys.version_info >= (3, 13):
                continue
            marker = ""
        name, _, expected = pin.strip().partition("==")
        try:
            if expected and not marker.strip() and version(name) == expected:
                continue
        except PackageNotFoundError:
            pass
        python = Path(sys.executable).with_name("python.exe")
        subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                        "-r", str(requirements)], creationflags=subprocess.CREATE_NO_WINDOW, check=True)
        break


# A cached build is self-contained. Hand off before loading Tk, HTTP and image libraries.
if __name__ == "__main__" and os.name == "nt" and not FROZEN:
    if "--source" not in sys.argv and launch_local_app():
        sys.exit(0)
    if "--ensure-packages" in sys.argv:
        try:
            ensure_packages()
        except (OSError, subprocess.CalledProcessError):
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, "Could not install packages. From the repository root, run python -m pip install -r desktop/requirements.txt for details.", "NeverIdle", 16)
            sys.exit(1)


import base64
import collections
from contextlib import contextmanager
import ctypes
import hmac
import io
import json
import queue
import random
import re
import secrets
import shutil
import socket
import struct
import tempfile
import threading
import time
import zipfile
from urllib.parse import parse_qs, quote, urlparse

import tkinter as tk
if __package__:
    from .client_changes import CHANNEL, ClientChanges
else:
    from client_changes import CHANNEL, ClientChanges
from tkinter import filedialog, messagebox, ttk

try:
    import psutil
    import requests
except ImportError:
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("Missing packages", "Run this first:\n\npip install requests psutil")
    sys.exit(1)

APP_TITLE = "NeverIdle"
APP_VERSION = "1.3.0"
GITHUB_REPO = "vsajinu/NeverIdle"  # releases (the installer) and the update check
RES = Path(getattr(sys, "_MEIPASS", HERE))  # bundled files (logo) inside the exe build
OLD_DATA_DIR = _LOCAL / "RobloxAutoRejoiner"  # where versions before 1.0 kept them
CONFIG_PATH = DATA_DIR / "config.json"
LOG_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "Roblox" / "logs"
PROC_NAME = "robloxplayerbeta.exe"
_player_names = set()
HEARTBEAT_SEC = 10 * 60  # how often the log says "all good"
AUTH_URL = "https://auth.roblox.com/v1/authentication-ticket"
USER_URL = "https://users.roblox.com/v1/users/authenticated"
SHARE_URL = "https://apis.roblox.com/sharelinks/v1/resolve-link"
PLACE_LAUNCHER = "https://assetgame.roblox.com/game/PlaceLauncher.ashx"
PRESENCE_URL = "https://presence.roblox.com/v1/presence/users"
PRESENCE_EVERY_SEC = 20  # network checks only
LOCAL_SCAN_SEC = 0.15
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"

DEFAULT_SETTINGS = {
    "check_interval_sec": 30,
    "seconds_between_launches": 3,  # start to start; see MIN_LAUNCH_GAP
    "launch_timeout_sec": 90,
    "min_seconds_between_rejoins": 20,
    "join_timeout_sec": 150,  # launched but never got into a game -> rejoin
    "auto_start": False,      # press Start by itself when the app opens
    "roblox_version": "newest",
    "roblox_current_build": "",
    "roblox_player_path": "",
    "close_to_tray": False,   # the X button hides the window in the tray instead of quitting
}
# The client logs "setStage: (stage:X)". UGCGame = in a game; LuaApp = sitting in the
# Roblox app (home page / For you / Charts) instead of a game.
STAGE_RE = re.compile(r"setStage: \(stage:(\w+)\)")
IN_GAME_RE = re.compile(r"! Joining game|stage:UGCGame")
APP_HOME_STAGES = {"LuaApp", "InitializedLuaApp"}
USERID_RE = re.compile(r"\buserid:(\d+)", re.IGNORECASE)


def last_userid(text):
    """The account a log is logged in as now. Use the LAST one: a tray process that
    Roblox handed a game to logs your main Roblox account first, then the alt."""
    found = USERID_RE.findall(text)
    return int(found[-1]) if found else None
# Anything in the Roblox log that means "you're not in the game anymore".
DEFAULT_PATTERNS = [
    r"Lost connection with reason(?:[ :#=]*\d+\b)?",
    r"Sending disconnect with reason(?:[ :#=]*\d+\b)?",
    r"Disconnection Notification",
    # The only line a game that ran out of memory still writes. Not 285: leaving by yourself.
    r"disconnect reason to (?:17|26[4-9]|27[0-9]|28[0-46-9]|5[0-9]{2}|7[0-9]{2})\b",
    r"Server Kick Message",                  # kicked (267)
    r"You (were|have been) kicked",
    r"Error Code: ?\d{3}",                   # any 3-digit Roblox error code
    r"server (has )?shut ?down",             # server shutdown (288)
    r"Failed to connect to the Game",        # 279
    r"Connection attempt failed",
    r"ConnectionLost|Connection lost",
    r"(?<!peer )ID ?= ?(17|26[4-9]|27[0-9]|28[0-9]|5[0-9]{2}|7[0-9]{2})\b",
]
# Old built-in patterns that turned out wrong: dropped from config.json on load.
RETIRED_PATTERNS = {
    r"ID ?= ?(17|26[4-9]|27[0-9]|28[0-9]|5[0-9]{2}|7[0-9]{2})\b",  # matched "Assigned peer id = 17"
}


# A game that ran out of memory repeats these lines until its log is gigabytes long.
SPAM_RE = re.compile(rb"[^\n]*\] Exception caught [^\n]*\n")
LOG_CHUNK = 4 << 20  # logs are read in pieces, so a huge one never has to fit in memory
LOG_OVERLAP = 256    # kept from the last piece, for a line split between two of them


def new_log_info(path):
    """What PresenceWatcher.update_log keeps about one Roblox log."""
    return {"path": path, "pos": 0, "uid": None, "join": -1, "dc": -1, "home": -1, "reason": ""}


def log_marks(text, patterns):
    """Positions of the last join, disconnect and Roblox-home-screen lines in a piece of
    log (-1 if none), plus the disconnect line itself. In game = join after the others."""
    join = max((m.start() for m in IN_GAME_RE.finditer(text)), default=-1)
    home = max((m.start() for m in STAGE_RE.finditer(text) if m.group(1) in APP_HOME_STAGES),
               default=-1)
    dc, dc_text = -1, ""
    for p in patterns:
        for m in p.finditer(text):
            if m.start() > dc:
                dc, dc_text = m.start(), m.group(0).strip()
    return join, dc, home, dc_text
CHECK_RETRY_SEC = 60  # wait after a check that couldn't finish
HUNG_CHECKS_BEFORE_REJOIN = 2  # frozen this many checks in a row -> rejoin

# ======================================================================== theme
BG = "#292929"        # main background (flat charcoal)
FIELD = "#1e1f28"     # the account list and log
ENTRY = "#3a3a3a"     # text boxes
BTN = "#292929"       # buttons: same as the window, thin dark edge
BTN_HOVER = "#3a3a3a"
BTN_PRESSED = "#1f1f1f"
BORDER = "#0d0d0d"    # button edges
EDGE = "#828790"      # frame around the list and log
FG = "#ffffff"
FG_DIM = "#a0a0a0"    # hint text
CARD = FIELD          # panels
ROW_ALT = FIELD       # no stripes
ACCENT = "#0078d4"
ACCENT_HOVER = "#4ca0e8"
HILITE = "#4a4a4a"     # hover / selected: light grey, not blue
PINK = "#ff6b6b"
CYAN = "#22d3ee"
GREEN = "#34d399"
YELLOW = "#fbbf24"
RED = "#f87171"
FONT = "Segoe UI"


SCALE = 1.0  # screen DPI / 96, set once the window exists


def px(n):
    """Scale a pixel size for the screen's DPI (so it's the same size on 4K)."""
    return max(1, round(n * SCALE)) if n else 0


def enable_dpi_awareness():
    """Tell Windows we draw at the real screen resolution, so it doesn't stretch
    (and blur) the window on high-DPI / 4K monitors."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # system DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def dark_titlebar(win):
    """Ask Windows 10/11 to draw this window's title bar dark."""
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        on = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new id, then old one)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                break
    except Exception:
        pass


class DarkMessages:
    """Drop-in for tkinter.messagebox in the app's own colors (the standard one is a
    white Windows dialog). Same calls: showinfo / showwarning / showerror / askyesno."""

    ICONS = {"info": ("ℹ", "CYAN"), "warning": ("⚠", "YELLOW"), "error": ("✖", "RED"),
             "question": ("?", "ACCENT")}

    def layout(self, parent, title, message, kind):
        win = tk.Toplevel(parent)
        win.withdraw()
        win.title(title or APP_TITLE)
        win.resizable(False, False)
        win.configure(bg=BG)
        if parent is not None and parent.winfo_viewable():
            win.transient(parent)
        body = ttk.Frame(win, padding=(px(18), px(16), px(18), px(14)))
        body.pack(fill="both", expand=True)
        glyph, color = self.ICONS[kind]
        icon = tk.Label(body, text=glyph, bg=BG, fg=globals()[color], font=(FONT, 20))
        icon.grid(row=0, column=0, sticky="n", padx=(0, px(14)))
        label = ttk.Label(body, text=message, wraplength=px(420), justify="left")
        label.grid(row=0, column=1, sticky="w")
        row = ttk.Frame(body)
        row.grid(row=1, column=0, columnspan=2, sticky="e", pady=(px(16), 0))
        return win, row, icon, label

    def _show(self, title, message, kind, buttons, parent=None, default=0, **_):
        """default: index of the highlighted button, the one Enter presses."""
        parent = parent or tk._default_root
        win, row, _icon, _label = self.layout(parent, title, message, kind)
        result = {"value": buttons[-1][1]}  # closing the window = last button (No / OK)

        def pick(value):
            result["value"] = value
            win.destroy()

        first = None
        for button in buttons:
            label, value = button
            b = ttk.Button(row, text=label, command=lambda v=value: pick(v),
                           style="Accent.TButton" if button is buttons[default] else "TButton")
            b.pack(side="left", padx=(px(8), 0))
            if button is buttons[default]:
                first = b
        win.bind("<Return>", lambda e: pick(buttons[default][1]))
        win.bind("<Escape>", lambda e: pick(buttons[-1][1]))
        win.protocol("WM_DELETE_WINDOW", lambda: pick(buttons[-1][1]))
        self.present(win, parent, first)
        win.wait_window()
        return result["value"]

    def present(self, win, parent, first):
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        if parent is not None and parent.winfo_viewable():
            x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
            y = parent.winfo_rooty() + (parent.winfo_height() - h) // 3
        else:
            x, y = (win.winfo_screenwidth() - w) // 2, (win.winfo_screenheight() - h) // 3
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        win.deiconify()
        dark_titlebar(win)
        win.lift()
        first.focus_set()
        try:
            win.grab_set()
        except tk.TclError:
            pass

    def showinfo(self, title=None, message="", **kw):
        return self._show(title, message, "info", [("OK", "ok")], **kw)

    def showwarning(self, title=None, message="", **kw):
        return self._show(title, message, "warning", [("OK", "ok")], **kw)

    def showerror(self, title=None, message="", **kw):
        return self._show(title, message, "error", [("OK", "ok")], **kw)

    def askyesno(self, title=None, message="", **kw):
        return self._show(title, message, "question", [("Yes", True), ("No", False)], **kw)

    def askanyway(self, title=None, message="", action="Continue Anyway", **kw):
        """A risky choice: Enter, Escape and closing the window all cancel."""
        return self._show(title, message, "warning", [(action, True), ("Cancel", False)], default=1, **kw)


messagebox = DarkMessages()  # every pop-up in the app uses the dark theme


class DarkMenu:
    """Small dropdown in the app's colors (Windows draws tk.Menu in its own light
    style). Same calls as tk.Menu for what the app uses: add_command, tk_popup."""

    def __init__(self, master, **_):
        self.master, self.items, self.win = master, [], None

    def add_command(self, label, command):
        self.items.append((label, command))

    def close(self, _e=None):
        if self.win is not None and self.win.winfo_exists():
            self.win.destroy()
        self.win = None

    def tk_popup(self, x, y):
        self.close()
        win = self.win = tk.Toplevel(self.master)
        win.overrideredirect(True)
        win.configure(bg=EDGE)
        win.attributes("-topmost", True)
        inner = tk.Frame(win, bg=BG)
        inner.pack(padx=1, pady=1)
        for label, command in self.items:
            item = tk.Label(inner, text=label, bg=BG, fg=FG, font=(FONT, 10), anchor="w",
                            padx=px(14), pady=px(7), cursor="hand2")
            item.pack(fill="x")
            item.bind("<Enter>", lambda e, w=item: w.configure(bg=HILITE))
            item.bind("<Leave>", lambda e, w=item: w.configure(bg=BG))
            item.bind("<ButtonRelease-1>", lambda e, c=command: (self.close(), c()))
        win.geometry(f"+{x}+{y}")
        win.bind("<Escape>", self.close)
        def focus_left(_e):  # clicked anywhere else (this app or another one): close
            def check():
                if win.winfo_exists() and win.focus_get() is not win:
                    self.close()
            win.after(50, check)

        win.bind("<FocusOut>", focus_left)
        win.focus_force()


APP_ICON = RES / "logo.ico"        # window, taskbar and pinned icon
APP_LOGO = RES / "logo-icon.png"   # same logo as an image (setup wizard)


def source_launcher():
    """(python, script) when this runs from source, also through a cached build of it, else
    None. Cached builds get deleted, so nothing in Windows may point at one."""
    if not FROZEN:
        return Path(sys.executable), Path(__file__).resolve()
    source, python = os.environ.get("NEVERIDLE_SOURCE"), os.environ.get("NEVERIDLE_PYTHON")
    if source and python and (DATA_DIR / "builds").resolve() in Path(sys.executable).resolve().parents:
        return Path(python), Path(source)
    return None


# Windows taskbar identity (groups and pins the app). The installer's shortcuts carry NeverIdle.App.
# Source runs have their own, because Windows caches one icon per id: a bad one sticks to it.
APP_ID = "NeverIdle.Source" if source_launcher() else "NeverIdle.App"


def launch_command(minimized=False):
    """The command that starts this app: NeverIdle.exe, or pythonw + the script."""
    launcher = source_launcher()
    if launcher:
        python, script = launcher
        pyw = python.with_name("pythonw.exe")
        cmd = f'"{pyw if pyw.exists() else python}" "{script}"'
    else:
        cmd = f'"{sys.executable}"'
    return cmd + (" --minimized" if minimized else "")


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def startup_enabled():
    """True if NeverIdle starts when you log in to Windows."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_TITLE)
        return True
    except OSError:
        return False


def set_startup(on):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_TITLE, 0, winreg.REG_SZ, launch_command(minimized=True))
        else:
            try:
                winreg.DeleteValue(k, APP_TITLE)
            except FileNotFoundError:
                pass


def migrate_data():
    """Versions before 1.0 kept their data in %LOCALAPPDATA%/RobloxAutoRejoiner and
    config.json next to the script. Move both to %LOCALAPPDATA%/NeverIdle, once."""
    import shutil
    if OLD_DATA_DIR.exists() and not DATA_DIR.exists():
        try:
            os.replace(OLD_DATA_DIR, DATA_DIR)
        except OSError:  # something in it is in use: copy what we can instead
            shutil.copytree(OLD_DATA_DIR, DATA_DIR, dirs_exist_ok=True,
                            ignore_dangling_symlinks=True, copy_function=shutil.copy2)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    old_cfg = HERE.parent / "config.json"
    if not FROZEN and old_cfg.exists() and not CONFIG_PATH.exists():
        shutil.move(str(old_cfg), str(CONFIG_PATH))


def already_running():
    """True if NeverIdle is already open; that window is brought to the front instead."""
    global _app_mutex
    k = ctypes.windll.kernel32
    k.CreateMutexW.restype = ctypes.c_void_p
    _app_mutex = k.CreateMutexW(None, False, "NeverIdle.SingleInstance")  # the installer checks it too
    if k.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return False
    tray = ctypes.windll.user32.FindWindowW(TRAY_CLASS, None)
    if tray:  # the running app restores itself (also from the tray)
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY: let it come to the front
        ctypes.windll.user32.PostMessageW(ctypes.c_void_p(tray), TrayIcon.WM_RESTORE, 0, 0)
        return True
    hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
    if hwnd:
        ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    return True


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def download_update(tag, release, folder, progress):
    """Accept only the expected GitHub asset and its single, verified installer."""
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", tag) or version_tuple(tag) <= version_tuple(APP_VERSION):
        raise ValueError("Invalid update version.")
    name = f"NeverIdle-Setup-{tag}"
    url = f"https://github.com/{GITHUB_REPO}/releases/download/v{tag}/{name}.zip"
    asset = next((a for a in release["assets"] if a.get("browser_download_url") == url), {})
    digest = asset.get("digest") or ""
    size = asset.get("size", 0)
    limit = 150 * 1024 * 1024
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest) or not 0 < size <= limit:
        raise ValueError("A verifiable installer is not available yet. Reopen NeverIdle to check again.")
    data = io.BytesIO()
    checksum = hashlib.sha256()
    with requests.get(url, stream=True, timeout=(10, 30)) as response:
        response.raise_for_status()
        for chunk in response.iter_content(256 * 1024):
            if data.tell() + len(chunk) > size:
                raise ValueError("Unexpected download size.")
            data.write(chunk)
            checksum.update(chunk)
            progress(data.tell() * 100 // size)
    if data.tell() != size or digest != "sha256:" + checksum.hexdigest():
        raise ValueError("The download failed verification. Please try again.")
    setup = folder / (name + ".exe")
    with zipfile.ZipFile(data) as archive:
        if archive.namelist() != [setup.name] or archive.getinfo(setup.name).file_size > limit:
            raise ValueError("Unexpected installer contents.")
        with archive.open(setup.name) as src, setup.open("xb") as dest:
            shutil.copyfileobj(src, dest)
    return setup


def start_update(setup):
    # Inno checks AppMutex before installing. Wait outside the app so Windows
    # has released the mutex and the files, even during a slow shutdown.
    helper = r"""
    $ErrorActionPreference = 'Stop'
    try {
        $app = Get-Process -Id $env:NEVERIDLE_PID -ErrorAction SilentlyContinue
        if ($app -and !$app.WaitForExit(30000)) { throw 'NeverIdle is still running.' }
        $result = Start-Process -FilePath $env:NEVERIDLE_SETUP -ArgumentList '/SILENT','/NORESTART','/NOCLOSEAPPLICATIONS','/UPDATE=1' -PassThru
        $result.WaitForExit()
        if ($result.ExitCode -ne 0) { throw "Setup exited with code $($result.ExitCode)." }
    } catch {
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show("Update failed. $($_.Exception.Message) Please reopen NeverIdle.", 'NeverIdle')
    } finally {
        Remove-Item -LiteralPath $env:NEVERIDLE_SETUP -ErrorAction SilentlyContinue
        [System.IO.Directory]::Delete([System.IO.Path]::GetDirectoryName($env:NEVERIDLE_SETUP))
    }
    """
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.Popen([str(powershell), "-NoProfile", "-NonInteractive", "-Command", helper],
                     env=dict(os.environ, NEVERIDLE_PID=str(os.getpid()), NEVERIDLE_SETUP=str(setup)),
                     cwd=setup.parent.parent, creationflags=subprocess.CREATE_NO_WINDOW)


def taskbar_identity(win):
    """Make a taskbar pin open THIS app with its own icon. Without this Windows only sees
    pythonw.exe: the pin would start Python with nothing to run and show Python's icon.
    Sets the window's System.AppUserModel relaunch properties (command, name, icon)."""
    if os.name != "nt":
        return
    try:
        from ctypes import wintypes as wt

        class GUID(ctypes.Structure):
            _fields_ = [("d1", wt.DWORD), ("d2", wt.WORD), ("d3", wt.WORD), ("d4", ctypes.c_ubyte * 8)]

        class PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", wt.DWORD)]

        class PROPVARIANT(ctypes.Structure):
            _fields_ = [("vt", wt.USHORT), ("r1", wt.USHORT), ("r2", wt.USHORT), ("r3", wt.USHORT),
                        ("val", ctypes.c_void_p), ("pad", ctypes.c_void_p)]

        def guid(text):
            g = GUID()
            ctypes.oledll.ole32.CLSIDFromString(text, ctypes.byref(g))
            return g

        ctypes.windll.ole32.CoInitialize(None)
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        store = ctypes.c_void_p()
        shell32 = ctypes.windll.shell32
        shell32.SHGetPropertyStoreForWindow.argtypes = [wt.HWND, ctypes.POINTER(GUID),
                                                        ctypes.POINTER(ctypes.c_void_p)]
        if shell32.SHGetPropertyStoreForWindow(
                hwnd, ctypes.byref(guid("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")),  # IPropertyStore
                ctypes.byref(store)) != 0 or not store:
            return
        vtbl = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        set_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY),
                                       ctypes.POINTER(PROPVARIANT))(vtbl[6])
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
        fmtid = guid("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}")  # System.AppUserModel.*

        keep = []

        def put(pid, text):
            buf = ctypes.create_unicode_buffer(text)
            keep.append(buf)
            pv = PROPVARIANT(vt=31, val=ctypes.cast(buf, ctypes.c_void_p))  # VT_LPWSTR
            set_value(store, ctypes.byref(PROPERTYKEY(fmtid, pid)), ctypes.byref(pv))

        put(2, launch_command())                           # RelaunchCommand
        put(4, APP_TITLE)                                  # RelaunchDisplayNameResource
        launcher = source_launcher()                       # RelaunchIconResource
        put(3, f"{launcher[1].with_name('logo.ico') if launcher else sys.executable},0")
        put(5, APP_ID)                                     # ID (last: it applies the others)
        release(store)
    except Exception:
        pass  # cosmetic: the app works without it


def status_tag(text):
    """Color group for an account's status text."""
    t = (text or "").lower()
    if t.startswith("running"):
        return "good"
    if any(k in t for k in ("expired", "failed", "never", "no game", "retrying")):
        return "bad"
    if any(k in t for k in ("launching", "waiting", "not responding")):
        return "warn"
    return "idle"


BLUE = "#60a5fa"
LOG_LEVELS = {"success": ("SUCCESS", GREEN), "info": ("INFO", BLUE), "warning": ("WARNING", YELLOW),
              "error": ("ERROR", RED), "retry": ("RETRY", ACCENT_HOVER),
              "plain": ("", FG)}  # plain: just the time and the message (the 10-minute heartbeat)
HEARTBEAT_TEXT = "All good - rejoiner is running"
ACTIVITY_DIR = DATA_DIR / "activity"


def log_level(text):
    """Best guess at a message's level, for messages that don't say."""
    t = text.lower()
    if any(k in t for k in ("retrying", "rejoining", "rejoin queued")):
        return "retry"
    if any(k in t for k in ("couldn't", "failed", "expired", "disconnected", "crashed", "kicked",
                            "error", "broken")):
        return "error"
    if any(k in t for k in ("warning", "no internet", "not responding", "frozen", "never",
                            "not in a game", "cancelled", "not added", "still launching", "killed")):
        return "warning"
    if any(k in t for k in ("joined", "already in game", "back in game", "recovered", "all good",
                            "ready", "launched", "added", "logged in", "internet is back", "is on")):
        return "success"
    return "info"


class ActivityLog:
    """What NeverIdle did, one JSON line per event: this session's file and the one before,
    so there is something to read after a crash or a bad night."""

    MAX_BYTES = 5 * 1024 * 1024  # then the file rolls over early

    def __init__(self):
        self.path = ACTIVITY_DIR / "session.jsonl"
        if ACTIVITY_DIR.exists():
            for old in ACTIVITY_DIR.glob("????-??-??.jsonl"):  # left by versions before 1.3.0
                try:
                    old.unlink()
                except OSError:
                    pass
        self.roll()

    def roll(self):
        try:
            os.replace(self.path, self.path.with_name("previous.jsonl"))
        except OSError:
            pass  # nothing logged yet

    def add(self, level, name, text):
        try:
            ACTIVITY_DIR.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size > self.MAX_BYTES:
                self.roll()
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.time(), "lv": level, "n": name or "", "m": text}) + "\n")
        except OSError:
            pass


def apply_theme(root):
    global SCALE
    SCALE = root.winfo_fpixels("1i") / 96
    root.tk.call("tk", "scaling", SCALE * 96 / 72)  # fonts in points follow the DPI
    root.configure(bg=BG)
    dark_titlebar(root)
    root.option_add("*Toplevel.background", BG)
    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", background=BG, foreground=FG, fieldbackground=FIELD,
                bordercolor=BORDER, lightcolor=BG, darkcolor=BG,
                troughcolor=FIELD, selectbackground=HILITE, selectforeground=FG,
                insertcolor=FG, arrowcolor=FG, font=(FONT, 10))
    s.map(".", foreground=[("disabled", FG_DIM)])
    # flat square buttons: window-coloured, thin dark edge, lighter on hover.
    # Start / Stop / Kill look the same, only their text is coloured.
    for name, fg, bold in (("TButton", FG, False), ("Accent.TButton", "#6fd08c", True),
                           ("Danger.TButton", PINK, True), ("CardDanger.TButton", PINK, True)):
        s.configure(name, background=BTN, foreground=fg, bordercolor=BORDER,
                    lightcolor=BTN, darkcolor=BTN, focuscolor=BTN, borderwidth=1,
                    padding=(px(14) if bold else px(10), px(4)),
                    font=(FONT, 10),
                    width=-4)  # size to the text (theme default is a wide minimum)
        s.map(name, background=[("disabled", BTN), ("pressed", BTN_PRESSED), ("active", BTN_HOVER)],
              lightcolor=[("pressed", BTN_PRESSED), ("active", BTN_HOVER)],
              darkcolor=[("pressed", BTN_PRESSED), ("active", BTN_HOVER)],
              foreground=[("disabled", FG_DIM)])
    s.configure("Card.TFrame", background=CARD)
    s.configure("Card.TLabel", background=CARD, foreground=FG)
    s.configure("CardDim.TLabel", background=CARD, foreground=FG_DIM, font=(FONT, 9))
    s.configure("Section.TLabel", background=BG, foreground=FG_DIM, font=(FONT, 9))
    s.configure("Update.Horizontal.TProgressbar", background=ACCENT, troughcolor=FIELD,
                lightcolor=ACCENT, darkcolor=ACCENT, bordercolor=BORDER, thickness=px(8))
    for w in ("TEntry", "TSpinbox"):
        s.configure(w, fieldbackground=ENTRY, foreground=FG, insertcolor=FG, bordercolor=ENTRY,
                    lightcolor=ENTRY, darkcolor=ENTRY, background=BTN)
        s.map(w, fieldbackground=[("disabled", "#303030"), ("readonly", ENTRY)],
              foreground=[("disabled", FG_DIM)],
              bordercolor=[("disabled", "#303030"), ("focus", ACCENT)],
              lightcolor=[("disabled", "#303030")], darkcolor=[("disabled", "#303030")])
    for w in ("TCheckbutton", "TRadiobutton"):  # white boxes, blue when ticked
        s.configure(w, background=BG, foreground=FG, indicatorbackground="#f3f3f3",
                    indicatorforeground=FG, focuscolor=BG, bordercolor="#858585")
        s.map(w, background=[("active", BG)], indicatorbackground=[("selected", ACCENT)])
    s.configure("TLabelframe", background=BG, bordercolor=EDGE)
    s.configure("TLabelframe.Label", background=BG, foreground=FG)
    s.configure("Treeview", background=FIELD, fieldbackground=FIELD, foreground=FG,
                bordercolor=FIELD, lightcolor=FIELD, darkcolor=FIELD, rowheight=px(32),
                font=(FONT, 11))
    s.map("Treeview", background=[("selected", HILITE)])
    # the accounts list and its Online column: no frame element (it insets the content
    # 2px), so the two sit flush and their header bars join into one
    s.layout("Flush.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    s.map("Flush.Treeview", background=[("selected", HILITE)])
    # no expand-arrow space in the first column: it only holds the presence dot
    s.layout("Treeview.Item", [("Treeitem.padding", {"sticky": "nswe", "children": [
        ("Treeitem.image", {"side": "left", "sticky": ""}),
        ("Treeitem.text", {"side": "left", "sticky": ""})]})])  # no focus box around the empty text
    # white header row with black text and light column dividers
    s.configure("Treeview.Heading", background="#ffffff", foreground="#000000", bordercolor="#e5e5e5",
                lightcolor="#ffffff", darkcolor="#e5e5e5", relief="flat", font=(FONT, 11),
                padding=(px(6), px(4)))
    s.map("Treeview.Heading", background=[("active", "#d9ebf9")], foreground=[("active", "#000000")])
    # light Windows-style scrollbar: grey thumb on a pale track
    s.configure("Vertical.TScrollbar", background="#858585", troughcolor="#f0f0f0",
                bordercolor="#f0f0f0", lightcolor="#858585", darkcolor="#858585",
                arrowcolor="#606060", gripcount=0)
    s.map("Vertical.TScrollbar", background=[("active", "#606060")],
          lightcolor=[("active", "#606060")], darkcolor=[("active", "#606060")])


# Pillow draws the smooth icons (gear, chart). Optional: without it they fall back.
try:
    from PIL import Image as _PILImage, ImageDraw as _PILDraw, ImageTk as _PILTk
except ImportError:
    _PILImage = None


def gear_image(size, color=FG):
    """Outline gear icon (8 rounded teeth, ring in the middle), drawn smooth."""
    import math
    from PIL import ImageChops, ImageFilter
    ss = 8
    n = size * ss
    c = n / 2
    teeth, half, ramp = 8, math.radians(12.5), math.radians(9)
    pitch = 2 * math.pi / teeth
    pts = []
    for i in range(1440):
        t = 2 * math.pi * i / 1440
        k = (t + math.pi / 2) % pitch
        dist = min(k, pitch - k)  # angle to the nearest tooth's centre
        if dist <= half:
            f = 1.0
        elif dist >= half + ramp:
            f = 0.0
        else:
            x = (dist - half) / ramp
            f = 1 - x * x * (3 - 2 * x)  # smooth tooth corners
        r = n * 0.355 + n * (0.47 - 0.355) * f
        pts.append((c + r * math.cos(t), c + r * math.sin(t)))
    w = round(n * 0.062) | 1  # line thickness
    mask = _PILImage.new("L", (n, n), 0)
    _PILDraw.Draw(mask).polygon(pts, fill=255)
    outline = ImageChops.subtract(mask, mask.filter(ImageFilter.MinFilter(2 * w + 1)))
    d = _PILDraw.Draw(outline)
    for rr, fill in ((n * 0.17, 255), (n * 0.17 - w, 0)):  # the ring
        d.ellipse((c - rr, c - rr, c + rr, c + rr), fill=fill)
    img = _PILImage.new("RGBA", (n, n), color)
    img.putalpha(outline)
    return _PILTk.PhotoImage(img.resize((size, size), _PILImage.LANCZOS))


def stats_image(size, color=FG):
    """Bar-chart icon (three rounded bars on a baseline) to sit next to the gear."""
    ss = 8
    n = size * ss
    img = _PILImage.new("RGBA", (n, n), (0, 0, 0, 0))
    d = _PILDraw.Draw(img)
    w = round(n * 0.062) | 1
    base = n * 0.86
    bar_w = n * 0.17
    for x, top in ((0.17, 0.52), (0.415, 0.22), (0.66, 0.38)):
        x1 = n * x
        d.rounded_rectangle((x1, n * top, x1 + bar_w, base - w * 1.6), radius=bar_w / 3,
                            outline=color, width=w)
    d.rounded_rectangle((n * 0.08, base - w / 2, n * 0.92, base + w / 2), radius=w / 2, fill=color)
    return _PILTk.PhotoImage(img.resize((size, size), _PILImage.LANCZOS))


def pulse_image(size, color=FG):
    """Pulse-line icon (flat, a spike in the middle), drawn smooth."""
    ss = 8
    n = size * ss
    img = _PILImage.new("RGBA", (n, n), (0, 0, 0, 0))
    w = max(ss * 2, round(n / 9))
    pts = [(0.06, 0.55), (0.32, 0.55), (0.42, 0.30), (0.56, 0.78), (0.66, 0.55), (0.94, 0.55)]
    _PILDraw.Draw(img).line([(x * n, y * n) for x, y in pts], fill=color, width=w, joint="curve")
    return _PILTk.PhotoImage(img.resize((size, size), _PILImage.LANCZOS))


def make_card(parent):
    """A card panel: square with a thin border. Returns (outer, inner) - the same frame
    twice, kept as a pair so callers don't change."""
    f = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=EDGE)
    return f, f


# ======================================================================= config
# Cookies are encrypted on disk with Windows DPAPI: only this Windows user on this PC
# can decrypt them, so a copied config.json (malware, backups, a shared zip) is useless.
DPAPI_PREFIX = "dpapi:"
_DPAPI_ENTROPY = b"NeverIdle.ROBLOSECURITY"


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, protect):
    buf = ctypes.create_string_buffer(data, len(data))
    src = _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    ent_buf = ctypes.create_string_buffer(_DPAPI_ENTROPY, len(_DPAPI_ENTROPY))
    ent = _DataBlob(len(_DPAPI_ENTROPY), ctypes.cast(ent_buf, ctypes.POINTER(ctypes.c_char)))
    out = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    # (data in, description, entropy, reserved, prompt, CRYPTPROTECT_UI_FORBIDDEN, data out)
    if not fn(ctypes.byref(src), None, ctypes.byref(ent), None, None, 0x1, ctypes.byref(out)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def encrypt_cookie(cookie):
    if not cookie:
        return cookie
    return DPAPI_PREFIX + base64.b64encode(_dpapi(cookie.encode("utf-8"), True)).decode("ascii")


def decrypt_cookie(stored):
    """The plain cookie. Old plain-text entries are returned as they are."""
    if not stored.startswith(DPAPI_PREFIX):
        return stored
    return _dpapi(base64.b64decode(stored[len(DPAPI_PREFIX):]), False).decode("utf-8")


# The smallest Launch Gap in Settings (seconds from one launch's start to the next).
MIN_LAUNCH_GAP = 3


def fix_settings(settings):
    # Previous used automatic backups. Never silently pick a custom EXE for the user.
    if settings.get("roblox_version") not in ("current", "custom"):
        settings["roblox_version"] = "newest"
    if not isinstance(settings.get("roblox_current_build"), str):
        settings["roblox_current_build"] = ""
    if not isinstance(settings.get("roblox_player_path"), str):
        settings["roblox_player_path"] = ""
    try:
        gap = int(settings.get("seconds_between_launches", MIN_LAUNCH_GAP))
    except (TypeError, ValueError):
        gap = MIN_LAUNCH_GAP
    settings["seconds_between_launches"] = max(MIN_LAUNCH_GAP, min(120, gap))
    return settings


def protected(stored):
    """A credential as it goes to disk: encrypted, unless it already is."""
    return stored if not stored or stored.startswith(DPAPI_PREFIX) else encrypt_cookie(stored)


def back_up_locked_config(cfg):
    """Keep a config.json whose logins this Windows user can't decrypt, before anything is
    dropped from it. Returns the backup's path; an error here must stop the load."""
    keep = {**cfg, "accounts": [{**a, "cookie": protected((a.get("cookie") or "").strip())}
                                for a in cfg.get("accounts", [])]}
    if isinstance(cfg.get("web"), dict):
        keep["web"] = transform_remote(remote_cfg(cfg["web"]), protected)
    path = CONFIG_PATH.with_name("config.undecryptable.json")
    if path.exists():
        path = CONFIG_PATH.with_name(f"config.undecryptable-{time.strftime('%Y%m%d-%H%M%S')}.json")
    path.write_text(json.dumps(keep, indent=2), encoding="utf-8")
    return path


def load_config():
    """The settings, with logins decrypted. Windows can lose the key to them (another PC or
    user, a reset password): those parts are backed up and reset, never a refusal to open."""
    cfg = {}
    if CONFIG_PATH.exists():
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    top_place = cfg.get("place_id")
    top_code = cfg.get("private_server_link_code") or ""
    accounts = []
    plain_found = False
    locked, locked_parts = [], []  # accounts and features that couldn't be decrypted
    for a in cfg.get("accounts", []):
        stored = (a.get("cookie") or "").strip()
        if not stored or stored.startswith("PASTE"):
            continue  # skip example placeholders
        try:
            cookie = decrypt_cookie(stored).strip()
        except (OSError, ValueError):
            locked.append(a.get("name") or "account")
            continue
        plain_found = plain_found or not stored.startswith(DPAPI_PREFIX)
        accounts.append({
            "id": a.get("id") or uuid.uuid4().hex[:8],
            "name": a.get("name") or "account",
            "cookie": cookie,
            "place_id": a.get("place_id", top_place),
            "link_code": a.get("link_code", top_code) or "",
            "enabled": a.get("enabled", True),
            "fullscreen": bool(a.get("fullscreen", False)),
            "position": a.get("position"),
            "fps_cap": fps_cap_value(a.get("fps_cap")),
        })
    web = remote_cfg(cfg.get("web"))
    stored_web = cfg.get("web") or {}
    credentials = [stored_web.get("token"), *(d["key"] for d in web["devices"])]
    migrate = any(v and not v.startswith(DPAPI_PREFIX) for v in credentials)
    try:
        web = transform_remote(web, decrypt_cookie)
    except (OSError, ValueError):
        locked_parts.append("Remote (pair your devices again)")
        web = remote_cfg({"relay": web["relay"]} if web.get("relay") else {})
    discord = discord_cfg(cfg.get("discord", {}))
    try:
        decrypt_cookie(discord["webhook"])
    except (OSError, ValueError):
        locked_parts.append("Discord webhook")
        discord["webhook"] = ""
    backup = back_up_locked_config(cfg) if locked or locked_parts else None
    result = {
        "settings": fix_settings({**DEFAULT_SETTINGS, **cfg.get("settings", {})}),
        # always keep the built-in patterns; anything extra in config.json is added on top
        "disconnect_patterns": DEFAULT_PATTERNS + [
            p for p in cfg.get("disconnect_patterns", [])
            if p not in DEFAULT_PATTERNS and p not in RETIRED_PATTERNS],
        "accounts": accounts,
        "hide_usernames": bool(cfg.get("hide_usernames", False)),
        "onboarded": bool(cfg.get("onboarded", False)),  # the first-run setup wizard was done
        "game_names": dict(cfg.get("game_names", {})),  # place id -> game name (cache)
        # main window size/position ("WxH+X+Y") and whether it was maximized, at last close
        "window": {k: v for k, v in dict(cfg.get("window") or {}).items()
                   if k in ("geometry", "zoomed")},
        # Remote: off by default. token = proves to the relay this PC owns its room;
        # devices = paired phones, each with its own key and role (view / control).
        "web": web,
        # Discord: status on the profile and webhook alerts (webhook kept DPAPI-encrypted)
        "discord": discord,
    }
    if backup or plain_found or migrate or (web["enabled"] and not stored_web.get("token")):
        save_config(result)  # encrypt cookies left in plain text by older versions
    if backup:  # only for the warning at startup, never saved
        result["locked"] = (locked, locked_parts, backup)
    return result


def remote_cfg(w):
    w = dict(w or {})
    devices = [{"id": str(d["id"]), "name": str(d.get("name") or "Device"), "key": str(d["key"]),
                "role": "control" if d.get("role") == "control" else "view",
                "added": float(d.get("added") or 0)}
               for d in w.get("devices") or [] if isinstance(d, dict) and d.get("id") and d.get("key")]
    out = {"enabled": bool(w.get("enabled", False)),
           "token": w.get("token") or secrets.token_urlsafe(32), "devices": devices}
    if w.get("relay"):
        out["relay"] = str(w["relay"])
    return out  # the old Wi-Fi view's "port", "key" and "control" are dropped


def transform_remote(web, transform):
    return {**web, "token": transform(web["token"]),
            "devices": [{**d, "key": transform(d["key"])} for d in web["devices"]]}


def save_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    disk = {**cfg, "accounts": [{**a, "cookie": encrypt_cookie(a.get("cookie", ""))}
                                for a in cfg.get("accounts", [])]}
    disk["web"] = transform_remote(remote_cfg(cfg.get("web")), encrypt_cookie)
    tmp = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
    tmp.write_text(json.dumps(disk, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)


# ================================================================= roblox web
def session_for(cookie):
    s = requests.Session()
    s.cookies.set(".ROBLOSECURITY", cookie.strip(), domain=".roblox.com")
    s.headers.update({"User-Agent": UA, "Referer": "https://www.roblox.com/",
                      "Origin": "https://www.roblox.com"})
    return s


def post_csrf(s, url, **kw):
    r = s.post(url, timeout=15, **kw)
    token = r.headers.get("x-csrf-token")
    if r.status_code == 403 and token:
        s.headers["X-CSRF-TOKEN"] = token
        r = s.post(url, timeout=15, **kw)
    return r


class CookieExpired(RuntimeError):
    """Roblox refused the login. Trying again won't help until the user signs in again."""


def get_user(cookie):
    r = session_for(cookie).get(USER_URL, timeout=15)
    if r.status_code == 401:
        raise CookieExpired("Cookie is invalid or expired.")
    r.raise_for_status()
    return r.json()


def get_presence(session, uid):
    """Roblox presence type for this user: 0 offline, 1 online (site/app), 2 in game,
    3 in Studio, 4 invisible. Asked with the account's own session so privacy
    settings never hide it."""
    r = post_csrf(session, PRESENCE_URL, json={"userIds": [uid]})
    r.raise_for_status()
    p = r.json()["userPresences"][0]
    return int(p.get("userPresenceType", 0))


def get_auth_ticket(cookie):
    r = post_csrf(session_for(cookie), AUTH_URL, json={})
    ticket = r.headers.get("rbx-authentication-ticket")
    if not ticket:
        if r.status_code == 401:
            raise RuntimeError("cookie expired")
        raise RuntimeError(f"couldn't get login ticket (HTTP {r.status_code})")
    return ticket


def resolve_share_link(cookie, code):
    r = post_csrf(session_for(cookie), SHARE_URL, json={"linkId": code, "linkType": "Server"})
    try:
        data = r.json()["privateServerInviteData"]
        return int(data["placeId"]), data["linkCode"]
    except Exception:
        raise ValueError(
            "Couldn't read that share link (it may be expired, or the account can't join it).\n"
            "Try the older style link with privateServerLinkCode= in it instead.")


def build_launch_uri(ticket, place_id, link_code=""):
    tracker = random.randint(10**11, 10**12 - 1)
    if link_code:
        pl = (f"{PLACE_LAUNCHER}?request=RequestPrivateGame&placeId={place_id}"
              f"&linkCode={link_code}&browserTrackerId={tracker}")
    else:
        pl = (f"{PLACE_LAUNCHER}?request=RequestGame&browserTrackerId={tracker}"
              f"&placeId={place_id}&isPlayTogetherGame=false"
              f"&joinAttemptId={uuid.uuid4()}&joinAttemptOrigin=PlayButton")
    return ("roblox-player:1+launchmode:play"
            f"+gameinfo:{ticket}+launchtime:{int(time.time() * 1000)}"
            f"+placelauncherurl:{quote(pl, safe='')}"
            f"+browsertrackerid:{tracker}+robloxLocale:en_us+gameLocale:en_us")


def fetch_game_name(place_id):
    """The game's name on Roblox (public info, no login needed)."""
    u = requests.get(f"https://apis.roblox.com/universes/v1/places/{place_id}/universe",
                     headers={"User-Agent": UA}, timeout=10)
    u.raise_for_status()
    g = requests.get("https://games.roblox.com/v1/games",
                     params={"universeIds": u.json()["universeId"]},
                     headers={"User-Agent": UA}, timeout=10)
    g.raise_for_status()
    return g.json()["data"][0]["name"]


def parse_place(text):
    text = text.strip()
    m = re.search(r"/games/(\d+)", text)
    if m:
        return int(m.group(1))
    if text.isdigit():
        return int(text)
    return None


def parse_private(text):
    """Returns (place_id or None, link_code or None, share_code or None)."""
    text = text.strip()
    if "roblox.com" in text or text.startswith("http"):
        u = urlparse(text if text.startswith("http") else "https://" + text)
        q = parse_qs(u.query)
        m = re.search(r"/games/(\d+)", u.path)
        place = int(m.group(1)) if m else None
        if "privateServerLinkCode" in q:
            return place, q["privateServerLinkCode"][0], None
        if "code" in q:
            return None, None, q["code"][0]
        raise ValueError("That link doesn't look like a private server link.")
    return None, text, None  # bare link code


# ============================================================ windows / process
_mutex_handle = None
_mutex_owned = False


def grab_singleton_mutex():
    """Hold Roblox's single-instance mutex so every client thinks it's the only one."""
    global _mutex_handle, _mutex_owned
    if os.name != "nt" or _mutex_owned:
        return True
    # Always acquire on the Tk thread. Reuse the handle if Roblox owned it at startup.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if not _mutex_handle:
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        _mutex_handle = kernel32.CreateMutexW(None, True, "ROBLOX_singletonMutex")
        if not _mutex_handle:
            return False
        if ctypes.get_last_error() != 183:  # newly created with initial ownership
            _mutex_owned = True
            return True
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    _mutex_owned = kernel32.WaitForSingleObject(_mutex_handle, 0) in (0, 0x80)
    return _mutex_owned


TRAY_FLAG = "--launch-to-tray"  # how Roblox starts its background tray process
GAME_WINDOW_CLASS = "WINDOWSCLIENT"  # class of a Roblox game window


def _window_classes_by_pid():
    """pid -> set of its top-level window class names."""
    out = collections.defaultdict(set)
    if os.name != "nt":
        return out
    u32 = ctypes.windll.user32
    enum = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _):
        owner = ctypes.c_ulong()
        u32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(owner))
        cls = ctypes.create_unicode_buffer(64)
        u32.GetClassNameW(ctypes.c_void_p(hwnd), cls, 64)
        out[owner.value].add(cls.value)
        return True

    u32.EnumWindows(enum(cb), None)
    return out


def is_player_process(process, name):
    name = (name or "").lower()
    return name == PROC_NAME or (name in _player_names and Path(process.exe()) in _verified_players)


def _roblox_procs():
    """Every RobloxPlayerBeta.exe as a dict:
    pid, tray (started as Roblox's tray process), game (has a game window),
    started (time), exe (install path)."""
    classes = _window_classes_by_pid()
    out = []
    for p in psutil.process_iter(["name"]):
        try:
            if not is_player_process(p, p.info["name"]):
                continue
            out.append({"pid": p.pid, "tray": TRAY_FLAG in " ".join(p.cmdline()),
                        "game": GAME_WINDOW_CLASS in classes.get(p.pid, ()),
                        "started": p.create_time(), "exe": p.exe()})
        except psutil.Error:
            pass
    return out


def _idle_tray(p):
    """A tray process with no game in it. (Roblox hands new launches to its tray
    process, so a tray process can end up running a game: that one has a window.)"""
    return p["tray"] and not p["game"]


def roblox_pids():
    """Roblox clients that are (or may become) games: everything but idle tray processes."""
    return {p["pid"] for p in _roblox_procs() if not _idle_tray(p)}


# ===================================================================== monitor
class _PdhValue(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_uint32), ("doubleValue", ctypes.c_double)]


class _PdhItem(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PdhValue)]


class GpuCounters:
    """Per-process GPU use from Windows' own performance counters (what Task Manager
    shows): engine utilization % and dedicated video memory. read() -> {pid: (pct, bytes)}.
    Anything missing (old Windows, no GPU counters) just gives {}."""
    PDH_FMT_DOUBLE, PDH_MORE_DATA = 0x200, 0x800007D2

    def __init__(self):
        self.ok = False
        try:
            self.pdh = ctypes.WinDLL("pdh")
            self.q = ctypes.c_void_p()
            if self.pdh.PdhOpenQueryW(None, None, ctypes.byref(self.q)):
                return
            self.util, self.mem = ctypes.c_void_p(), ctypes.c_void_p()
            add = self.pdh.PdhAddEnglishCounterW
            if (add(self.q, r"\GPU Engine(*)\Utilization Percentage", None, ctypes.byref(self.util))
                    or add(self.q, r"\GPU Process Memory(*)\Dedicated Usage", None, ctypes.byref(self.mem))):
                self.pdh.PdhCloseQuery(self.q)
                return
            self.pdh.PdhCollectQueryData(self.q)
            self.ok = True
        except (OSError, AttributeError):
            pass

    def _array(self, counter):
        size, count = ctypes.c_uint32(0), ctypes.c_uint32(0)
        get = self.pdh.PdhGetFormattedCounterArrayW
        if (get(counter, self.PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
                & 0xFFFFFFFF) != self.PDH_MORE_DATA:
            return []
        buf = (ctypes.c_byte * size.value)()
        if get(counter, self.PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf):
            return []
        items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
        return [(items[i].szName or "", items[i].FmtValue.doubleValue) for i in range(count.value)
                if items[i].FmtValue.CStatus in (0, 1)]  # valid / new data

    def read(self):
        if not self.ok or self.pdh.PdhCollectQueryData(self.q):
            return {}
        out = {}
        for counter, slot in ((self.util, 0), (self.mem, 1)):
            for name, v in self._array(counter):
                m = re.match(r"pid_(\d+)_", name)
                if m:
                    cur = list(out.get(int(m[1]), (0.0, 0)))
                    cur[slot] += v if slot == 0 else int(v)
                    out[int(m[1])] = tuple(cur)
        return out

    def close(self):
        if self.ok:
            self.pdh.PdhCloseQuery(self.q)
            self.ok = False


class ResourceMonitor:
    """What every Roblox client uses, sampled every 2 s in the background while the
    Information window is open: CPU, memory (working set), commit (private bytes), GPU,
    video memory and I/O. latest() gives the last sample; history() the totals over time."""
    EVERY = 2.0
    KEEP = 90  # samples of history (3 minutes)

    def __init__(self):
        self.lock = threading.Lock()
        self.idle_deadline = None  # Remote stops sampling when its last viewer leaves
        self._latest = None
        self._history = collections.deque(maxlen=self.KEEP)
        self.stop_evt = threading.Event()
        self.procs, self.io_prev = {}, {}

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def stop(self):
        self.stop_evt.set()

    def latest(self):
        with self.lock:
            return self._latest

    def history(self):
        with self.lock:
            return list(self._history)

    def run(self):
        gpu = GpuCounters()
        ncpu = psutil.cpu_count() or 1
        psutil.cpu_percent(None)
        try:
            while not self.stop_evt.is_set():
                if self.idle_deadline is not None and time.monotonic() >= self.idle_deadline:
                    break
                try:
                    self.sample(gpu, ncpu)
                except Exception:
                    pass  # one bad sample: try again next time
                self.stop_evt.wait(self.EVERY)
        finally:
            gpu.close()

    def sample(self, gpu, ncpu):
        now = time.time()
        gpu_use = gpu.read()
        rows = []
        for info in _roblox_procs():
            if _idle_tray(info):
                continue
            pid = info["pid"]
            try:
                p = self.procs.get(pid)
                if p is None:
                    p = self.procs[pid] = psutil.Process(pid)
                    p.cpu_percent(None)  # the first call only starts the clock
                    cpu = None
                else:
                    cpu = p.cpu_percent(None) / ncpu  # share of the whole PC, like Task Manager
                with p.oneshot():
                    mem = p.memory_info()
                    io = p.io_counters()
            except psutil.Error:
                self.procs.pop(pid, None)
                continue
            prev = self.io_prev.get(pid)
            self.io_prev[pid] = (now, io.read_bytes, io.write_bytes)
            rd = wr = None
            if prev and now > prev[0]:
                rd = max(0, io.read_bytes - prev[1]) / (now - prev[0])
                wr = max(0, io.write_bytes - prev[2]) / (now - prev[0])
            g_pct, g_mem = gpu_use.get(pid, (None, None))
            rows.append({"pid": pid, "game": info["game"], "started": info["started"], "cpu": cpu,
                         "mem": getattr(mem, "wset", mem.rss), "commit": getattr(mem, "private", mem.vms),
                         "gpu": g_pct, "vram": g_mem, "read": rd, "write": wr})
        alive = {r["pid"] for r in rows}
        for d in (self.procs, self.io_prev):
            for pid in [k for k in d if k not in alive]:
                del d[pid]
        vm = psutil.virtual_memory()

        def total(key):
            return sum(r[key] or 0 for r in rows)

        totals = {"t": now, "clients": len(rows), "cpu": total("cpu"), "mem": total("mem"),
                  "commit": total("commit"), "gpu": min(100.0, total("gpu")), "vram": total("vram"),
                  "io": total("read") + total("write"), "read": total("read"), "write": total("write"),
                  "pc_cpu": psutil.cpu_percent(None), "pc_mem": vm.percent, "pc_total": vm.total,
                  "has_gpu": gpu.ok}
        with self.lock:
            self._latest = {"rows": rows, "totals": totals}
            self._history.append(totals)


def fmt_bytes(n, rate=False):
    """844 MB / 2.9 GB / 761 KB/s."""
    if n is None:
        return "—"
    suffix = "/s" if rate else ""
    if n < 1024 ** 2:
        return f"{n / 1024:.0f} KB{suffix}"
    if n < 1024 ** 3:
        return f"{n / 1024 ** 2:,.0f} MB{suffix}"
    return f"{n / 1024 ** 3:.1f} GB{suffix}"


def fmt_cpu(p):
    if p is None:
        return "—"
    return f"{p:.1f}%" if p < 10 else f"{p:.0f}%"


# ===================================================================== discord
# Two optional extras, both off until turned on in the Discord window:
#  * Status: "Playing NeverIdle" on the user's Discord profile, through the Discord app on
#    this PC (its local pipe; nothing goes over the internet from here).
#  * Alerts: messages in a channel of the user's choosing, through a webhook they paste.
DISCORD_APP_ID = "1582479589614166068"  # Discord Developer Portal -> the "NeverIdle" application -> Application ID
DISCORD_LOGO_PNG = "iVBORw0KGgoAAAANSUhEUgAAAIAAAACACAYAAADDPmHLAAAPU0lEQVR42u2de+xlV1XHP+vcO+9x2tIwfdACbdqhD6edtnagOANFaXxgEC0NampLoi2hESiEGA0PFY2BRgXDP8QX7digVUMkKiE0geKAqTPVmcGJ09KWamdKhQQGh7bz+N17v/5x1p7Znjnn/u7jnHPv79e9kpNzc3+/c+7a6733XmttSJAgQYIECRIkSJAgQYIECRIkSJAgQYIECRIkSJAgQYIECRIsN7ClhKwkc5zD1TczzQFOHUDhmjVOy0YAnLjZvDB7QqEYzDPeNqcanpUxXNJq4OXANcBm4E+BpwEzs0HLuGbO4EuB24F9wB7goJkdqxCIwbxZiO4cacvAmSgnFJI2ANcD24CrgS3Ay4CV/vhGM7vTmdG+9phJ0oeAW/2r48AzkvYAXwe+Buw2syNAryA82TxYNZuxaVesua7hVwHbgR8FXgucU/KKAdD3+3XAf7ZpBSRlZjaQdA3wr/51x8dUhG8D/+LC8M/Af8QWwoXB5t1V1EW4jqRO4buXSrpd0n2SnpI00OmwIKknqR/9vef3v4wIeZqgFa6scHX8Kn7//56rMP9I+rsCLgPHsec4F6HvY7zPx/zSEvpky8oCBBNvZrEJ3ADcBPws8NPA2YXHelEsUIVj0JYTbjWeiAIvIpdSl7/PIpr1gSuAf3c3uhiOwbUVXe53gc8DnwMedFcRfrPbhouwhoMkM7N+JAivA34ReBNwQcGkD5yB4+DV92f+2MzursBjDbAKWAusjq41fgk4ChyLrqN+HTezoxXv/RPgjgiHkcgS4Z0VXMYh4B+Bz5jZztgqFF3l3AtA8JH++UzgZo+UtxeIEYg3KR6BoN8D3uZMvhg432cLF/j9rMhHx/eiMA0K9+/5LOOgX98CvgksAH8DbHAcpsF/UGLpvgLcC3w2WIWYpnMtAJLMo+OrgLc7Y84vmPfOUluEaiNEcqGL3cRB4K+BT5vZgUDbuRWAKDq+1iPedZF2WUWUXBfxLCIihRXDxcavIe9V9PfF4pK6IGh6oNf3ge1mtr9uS2ANLOJ0gJ3Aqz1AW9GStqtFq6IWx7Tg6x5fBW6MAtxaLEGdGhkk873O/L4j3hZT2nQpbY5ppdNyG/BuD6qzuRpIZPovAx7x6NqSn6/VEgh4AfgR4Bt1LXzV7ZM/6X5fifm1WwIB64E/dPNvc+ECJHVc+98KvHHMeXGC0aHjtH2TpLeYWb+4qtq6C4iWSdcAe4FLXFKzxK/GZgcGPA5c6y6BaQLCrIbAT8D7ybdFB4n5jULmNN4EvM9pn83EAkT74ReR74WvW4pZRkvYChwh3wM5OE1AmE27Hw58yIOTQWJ+q1bgDOCD0waEVtN+eCdN+2YyLez5msu+Sa3AtP76I+QrfWnaN5tp4Urgt6cJAm3CaV9f0k3AF1PgN/N4APLMqV2TWIFsih/9wCIbKQnacQUZ8BuTWgEbV/tdALYBDzW0mphgspyC15jZI+PuFo7LvJDS/L6Q1JnoPxduoAP8eqMWoBD570pJHXNlASDfNt7iiSMjW4FsAmF5D3nWyiDRfm5mBAOfEbxzXMW2MbX/FcB+8oWfNPWbLytgwGHgSjN7dlQrkI0pKLc58/uJ+XNnBfrkya+3jsNbGyPJc61r/0Vp7j+3wWAGHACuNrOFUZJIR2Fix7d935KYz1LYI7gcuCkqv5vaBYQExF8qZMgmmE8rIODtzjNN5QKi4O+V5AWYa1LwtySCwRc8GPyvxYLBbEQLcbMzPwV/SyMYXAu8eRQeLyYAfU/8eGui7ZKDN0dFOeO7gMj8bybvfNFJ5n9JuYHj7gaeHOYGshGsw89EGamJ+UvDDfTIK6IXdQPZIqXXkNfvz8NuVy+6+lHEyxzi15sxfkFRf2IxN2CLmP9LyRd/Vs7A/KvQM2CYoGYzsE7zjF/g1XPApmFLw90hRQgDl6CVMyj2GEQ1/MfJaw6eIK/Pz8jLzS8l7xbWKTzTNn4LHiMF/Cjg150BfmE2sJ68E8uOaKFo5JRvJD0Q9ehpC3rR/VOSrqjo/9ORdI2k+0uebQO/gaQ/k7S5rELH8bta0r0t46cCz3ZU9VAaWu0jab2kb0XNjdpk/h5JNxSFUlLXr6zwtzdIOtACkcO7vy5p2xj4vV7S/paFIDTTekrSqkIl16JpX0i6sfCipiEI2ee8iRRRBy+r6ACWRfhulPRQg0QO+H1e0lkT4He2pC+2KASDCO8tVVYgGxIYbh9lIaFmn7ob+AUzOxKyj82stBmCmcn/1pfUNbPvAD8HPBrFMHVBCOT2ALeY2eEJ8PuuL6jtbwC/YXFABtxQxe+sxPwHhl/XcsR6DLjTzI4G4o5RodRzIh8mz4oZNIDfCeAdZva8/9Yk+B1x/PotZVSH928tZHRXWwDf+19NXn1KC9F/KCn7CzPbOy7zC0TumNlDwGdDK9YardP9Zrbbf6M3BX5fBf5qrKicqcv/t0Zl/Fa5DhDN/7cA/xZl/lrD2n+UvPnzN6cpdIzS1q8nb89a1/z7uE/pHp0Sv0DPq8g7qTSdWBvTd5OZHSquB2QVEnNdpEHWQmXLl8zsSdeUibXCfbI8ltgb+cFpfD/ATjM7UAN+A7/vwyt5Go6xQgnZGvJm26cpfdXc8Moqn9GQj/py1DV82o4lXReCL9fgZ8OzX6oLv+gdX2kpDggCtnmoABQCwE0tVP3EvXP3j5rBMgY8WkO/gk6D+B1ouZ9CqVJnJQHgSvK8sraQ65O3VK9LG8I7np0yiI2bTzaB37dbCrIDjzdFMZ4NcwHnkh/KQIvNENWAWzlc8t00mz514/eDmvAbdWfwYk51cSm1AOHzJeR7ybR4asmaBga8qkYNWt0wfm0o2pnAhcXfK7MAFxb6+zYdoQKcVyMhrDCOSVvXWKT559UYE5XhRwt07rpyVwpA+HxBi3X/Ieh8VdRruC64vAYCDwr4MWf4jUvnlw8TgEFBMmkxc+V1HmXXMSfuR4dTTGtVTu6LzCl+48Yd51bGANHya5sBYPj9N0q6ZKx96yF5DOSni73GB96pAb83SNo0h/iNK8gbi9Y9K+QAGKef39PGjtUK4I4aGh+GxpV31bTjNu/4jSsA5xaU/bTBrIgEwFqsaRPwDkmbwqbJhM2repKuJ6+QrSsFK+B3p6TL5hC/cQTgnIKyn4bAqhkIQIhSzwDu84WowTimNupctgH4dDRtsxrx2wDcK2m1/9ak+P15zfiNA2e4klfuBayveU4+jpb13S/uALq+YtUdFn171k3XibuO/HydKxvQroDfq4EdklZMgN9ax2/zDCqsLeJvt0wAwj+sm2Gr91B88jbg7yWdZ2Y9X56O8+3CZZ510/Pi1X8CfirKgmkKv1smwO8VLeA3Cqwv5W+UBbw5yiYdaDYQ8uWelPSrfuxclYa9RNK7JB2aQVbwqPj9mqSDM8gKLssPfF7S+XEMYIVEkK3Aw5Hfm1UpWFyH8Cz5IVSPkJ+0iZ8nvJW8Q+bGkmdmjd/GCL9zZoDfsHrBHzazJwLPrRCkvJ5TDSBnXQg6GLWCeUaVQfOOX1Ve41Vm9lgQgG7F/jdz0vIk3o1T4Zw/qzgBNOE3PBjsjFIaxjwjnfCrD9fU7IkXXel4EgBe3M0jFqr8GMU/Jlh20PeZQKUFeCH1AGa5t5E7ESt9UQCOtVQLmGB2AnBsmAU4mizAi9MFxJmqPdoPTELfnxdDF9KQWdSbwXifqwoCAzxPfiBh24cgdqM6ud4yFYQg6GEq1i0knraREva/iwnACeA7LfUEDtk1PeAe4AtOjG6UiTNYJuf59CNBH/hY74mWidUSLoeLFr4bHz7sW5fHI03MGpbIh4H3m9nXfE9iK/DL5I0U4gTGXrSebkvkUMdYmAH+B/hb8jLzXT7efwD+gHzjqMm9l5DW1vft65Nt5LOSk8Dvjx+g2VWph8l30UJi6i4zexd5Uscd5LtsIac9iyxDf446lyvy6/1oD6Dr3+/0sVxhZu8OzHfYHe2+0jTzgQeGZiJF+WLbJO2O9pL7De5R/7fvma+hJOvWcfmEpH2Sjld0w1pwHAcN5zEMInosVHRPOy5pr+P8WsrzLtZ6HsPTDeZe9KP37g5NrRatb4iQXCPpo9FLmmy8FDpv3SqpW5JGjWfZXC7pLkmfkfTMIu8tE4xxr+J7quAZx+kuSZcNGcMKSbdHHcOa6sAWt7L7aJVyDesUerJNi6QbgU+QNxgYtTvmNB0395HnBT5gZs/ECSsFHNeTdwLZDrzKr4vJkzc7DZrTI+SdTB7zayew28yeK+u24p8vJE91u41TdfpN5AnE79wH3O0tc6hqvWOL9AvMPFHkh4DfAd47ZjLENAkW3yfv9XMf+QnlC/HRKCUCkTnzL3JhuIS8W+emqOA1i3y0Ffbv4339gS+YPAF8A3jcPz8GPAUcqfj9LHrHKvLuXLcBP++4tUW7jwO/ZWY/CG1zqs4OslFTmoM/Bj5M3n60KSkeFCpmngMu9/42J6PX6EwcKxOIgiCv86BspQdE3egeZhkL0f2Ef36+inARwxUTODpk65WcOmWFQoDYlPV8EPhdM9s5TOsnKWmygi+72QOd2OcMGmh1OpD0+3EDy0VwPNmcsaxj56TlXP6uk00hFwukouaQ9/gYFhoIRuOYbI+kmws41z+zcCKEmcJqSXcXgrGFmgQhBG5PSzqzKIATCG/xyiqu0/53CqExSWc5feqaSRWF6ZCk98StYCepWpq0HVv4/DKf8hyrURACsX5lFO2fy9WgU1bgnTXMooqMPyrpjySdV8aTtgZoBUEInbuPFlxDf0LmPxLMeCPmrB36ZJJW+hRXE9IiFpwXJO2QdHWZVZ7lQGNBuEzSx6JO4/FABiP6toGkH1uq2l9iBX5yjFhpUKI4h3w+v2luGF/h9+JA8Wxf7dpbEtz1KwgRpP2TS535JULwqSGuIF50UiG4u0vSS6roPI8DzgoWoSvpFkkPlgwwXmEL9wN+VsGSNP1DgtANkh4vjLWM6SckfcFnWt2CxmdLbeDdwndbJH3Y/Xu/oAEnXDu2T9uJY46twI/7uE+UWL5dkj4Y+/dIgWypa0CnZDp5vaTf802eIAwfWy6mf4gQfDzS/j2SPiLp2oL7tLnz8TW6h26JhG+T9JuS1k0z/15CruADkm4oUYxu25bPZkWMsCw6Se/9ZSYYIUtIVcvOy04AqoQhZKwsc4Zb1CBKy328CRIkSJAgQYIECRIkSJAgQYIECRIkSJAgQYIECRIkSJAgQYL24f8AklFYs9X6nrYAAAAASUVORK5CYII="
WEBHOOK_RE = re.compile(r"https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+")
# kind -> (label in the window, hint, colour, on by default, mention the user)
ALERT_KINDS = {
    "disconnect": ("Disconnected", "Kicked, the server shut down, an error code or the connection dropped.",
                   0xF87171, True, True),
    "crash": ("Window Closed", "A Roblox window closed without NeverIdle closing it.", 0xF87171, True, True),
    "frozen": ("Froze", "A window stopped responding (\"Not Responding\").", 0xFBBF24, True, True),
    "failed": ("Rejoin Failed", "A rejoin didn't get back in; NeverIdle tries again later.", 0xF87171, True, True),
    "rejoin_success": ("Rejoined", "Back in game after an automatic rejoin.", 0x34D399, True, False),
    "roblox_update": ("Roblox Updated", "Checks for a new Roblox version every 5 seconds when enabled.",
                      0xA78BFA, True, True),
    "client_change": ("Client Changes", "Channel changes, forced updates, installer activity and player files.",
                      0xF59E0B, True, True),
}


def webhook_avatar():
    """{"avatar_url": the NeverIdle logo, as served by the Remote site} - or nothing."""
    return {"avatar_url": REMOTE_RELAY.rstrip("/") + ICON_PATH} if REMOTE_RELAY.startswith("https://") else {}


def discord_cfg(d):
    d = dict(d or {})
    events = dict(d.get("events") or {})
    events.setdefault("client_change", events.get("roblox_update", True))
    return {"presence": bool(d.get("presence", False)), "webhook": str(d.get("webhook") or ""),
            "mention": str(d.get("mention") or ""),
            # the Roblox version last seen, so Roblox Updated fires once per update
            "seen_version": str(d.get("seen_version") or ""),
            "seen_build": str(d.get("seen_build") or ""),
            "events": {k: bool(events.get(k, spec[3])) for k, spec in ALERT_KINDS.items()}}


def discord_image(size, color=FG):
    """Discord's logo in one colour, for the footer button."""
    raw = _PILImage.open(io.BytesIO(base64.b64decode(DISCORD_LOGO_PNG))).convert("RGBA")
    solid = _PILImage.new("RGBA", raw.size, color)
    solid.putalpha(raw.getchannel("A"))
    return _PILTk.PhotoImage(solid.resize((size, size), _PILImage.LANCZOS))


def disconnect_detail(reason):
    code = re.search(r"\b(?:error code\s*:|reason(?: to)?[ :#=]*|ID\s*=)\s*(\d+)\b", reason, re.I)
    return f"Error Code: {code[1]}" if code else "Disconnect"


def mention_text(text):
    """What the user typed in Mention -> (content, allowed_mentions) or (None, None).
    A user ID (digits), or a role as &ID / <@&ID>."""
    t = text.strip().replace(" ", "")
    m = re.fullmatch(r"<?@?(&?)(\d{15,22})>?", t)
    if not m:
        return None, None
    if m[1]:
        return f"<@&{m[2]}>", {"roles": [m[2]]}
    return f"<@{m[2]}>", {"users": [m[2]]}


class DiscordAlerts:
    """Sends alerts to the webhook from a background thread, one at a time, so a slow or
    unreachable Discord never holds up the app. Keeps under Discord's rate limit."""

    def __init__(self, app):
        self.app = app
        self.q = queue.Queue(maxsize=50)
        threading.Thread(target=self.run, daemon=True).start()

    def send(self, webhook, payload, done=None):
        try:
            self.q.put_nowait((webhook, payload, done))
        except queue.Full:
            pass  # a flood of alerts: drop the extra ones

    def run(self):
        session = requests.Session()
        while True:
            webhook, payload, done = self.q.get()
            ok, why = False, ""
            for _ in range(3):
                try:
                    r = session.post(webhook, json=payload, timeout=10,
                                     headers={"User-Agent": f"NeverIdle/{APP_VERSION}"})
                    if r.status_code == 429:  # rate limited: wait as long as Discord says
                        why = "Discord rate limited this webhook"
                        time.sleep(max(0, float(r.json().get("retry_after", 2))))
                        continue
                    ok = r.ok
                    why = "" if ok else ("the webhook was deleted" if r.status_code == 404
                                         else f"Discord said {r.status_code}")
                except (requests.RequestException, ValueError) as e:
                    why = type(e).__name__
                break
            if done:
                self.app.post("discord_sent", done, ok, why)
            if ok and r.headers.get("X-RateLimit-Remaining") == "0":
                try:
                    time.sleep(max(0, float(r.headers.get("X-RateLimit-Reset-After", 1))))
                except ValueError:
                    time.sleep(1)


class DiscordPresence:
    """"Playing NeverIdle" on the user's Discord profile, through the Discord app's local
    pipe ("discord-ipc-N"). set(details, state, start) from the Tk thread; the
    thread (re)connects when Discord is open and clears the status when turned off."""

    def __init__(self):
        self.want = None  # (details, state, start) or None for "nothing shown"
        self.sent = None
        self.pipe = None
        self.wake = threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def set(self, activity):
        if activity != self.want:
            self.want = activity
            self.wake.set()

    def _frame(self, op, obj):
        data = json.dumps(obj).encode()
        self.pipe.write(struct.pack("<II", op, len(data)) + data)
        op_in, n = struct.unpack("<II", self.pipe.read(8))
        reply = json.loads(self.pipe.read(n) or b"{}")
        if op_in == 2:  # closed by Discord
            raise OSError(reply.get("message", "closed"))
        return reply

    def _connect(self):
        for i in range(10):
            try:
                self.pipe = open(rf"\\.\pipe\discord-ipc-{i}", "r+b", buffering=0)
                break
            except OSError:
                continue
        else:
            return False
        try:
            self._frame(0, {"v": 1, "client_id": DISCORD_APP_ID})
            return True
        except Exception:
            self._close()
            return False

    def _close(self):
        try:
            self.pipe and self.pipe.close()
        except OSError:
            pass
        self.pipe, self.sent = None, None

    def run(self):
        while True:
            self.wake.wait(30)
            self.wake.clear()
            want = self.want
            if not DISCORD_APP_ID or want == self.sent:
                continue
            if want is None:  # turned off: clear it, then let go of the pipe
                if self.pipe:
                    try:
                        self._frame(1, {"cmd": "SET_ACTIVITY", "args": {"pid": os.getpid()},
                                        "nonce": uuid.uuid4().hex})
                    except Exception:
                        pass
                self._close()
                self.sent = None
                continue
            if not self.pipe and not self._connect():
                continue  # Discord isn't open: try again in 30 s
            details, state, start = want
            activity = {"details": details, "state": state,
                        "assets": {"large_image": REMOTE_RELAY + ICON_PATH, "large_text": f"NeverIdle {APP_VERSION}"}}
            if start:
                activity["timestamps"] = {"start": int(start)}
            # Discord shows buttons to everyone else, not to you on your own profile
            activity["buttons"] = [{"label": "Get NeverIdle", "url": REMOTE_RELAY + "/"}]
            try:
                self._frame(1, {"cmd": "SET_ACTIVITY", "nonce": uuid.uuid4().hex,
                                "args": {"pid": os.getpid(), "activity": activity}})
                self.sent = want
            except Exception:
                self._close()  # Discord closed: reconnect next time


def tray_record(exe):
    """The tray process Roblox has on record for this install (new launches are handed
    to it). Returns (pid, window still exists), (0, False) if none, None if unreadable.
    Read-only: Roblox's shared memory '<exe path>.shm' holds the window at offset 0 and
    the pid at offset 8."""
    if os.name != "nt" or not exe:
        return None
    k32 = ctypes.windll.kernel32
    k32.OpenFileMappingW.restype = ctypes.c_void_p
    k32.MapViewOfFile.restype = ctypes.c_void_p
    k32.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
                                  ctypes.c_ulong, ctypes.c_size_t]
    k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k32.OpenFileMappingW(0x0004, False, "Local\\" + exe.replace("\\", "_") + ".shm")
    if not h:
        return 0, False  # no Roblox open for this install: nothing on record
    try:
        view = k32.MapViewOfFile(h, 0x0004, 0, 0, 16)  # FILE_MAP_READ
        if not view:
            return None
        try:
            hwnd, pid = struct.unpack_from("<QI", ctypes.string_at(view, 12))
        finally:
            k32.UnmapViewOfFile(view)
    finally:
        k32.CloseHandle(h)
    alive = bool(hwnd) and bool(ctypes.windll.user32.IsWindow(ctypes.c_void_p(hwnd)))
    return pid, alive


def stale_tray_record():
    """True if Roblox's tray record points at a process that's gone while other Roblox
    windows keep it alive. New launches then fail (they're handed to a dead window)
    until every Roblox window has been closed once."""
    procs = _roblox_procs()
    for exe in {p["exe"] for p in procs}:
        rec = tray_record(exe)
        if rec and rec[0] and not rec[1] and not psutil.pid_exists(rec[0]):
            return True
    return False


def installer_running():
    return any((p.info["name"] or "").lower() == "robloxplayerinstaller.exe"
               for p in psutil.process_iter(["name"]))


def installer_failure(since):
    """Ignore older installer runs, even if their dialogs closed during this launch."""
    failure = None
    try:
        logs = list(LOG_DIR.glob("RobloxPlayerInstaller_*.log"))
    except OSError:
        return None
    for f in logs:
        try:
            stat = f.stat()
            if getattr(stat, "st_birthtime", stat.st_ctime) < since:
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            if "another robloxplayerinstaller is running" in text.lower():
                return "busy"
            if "Reporting Installer Failure" in text:
                failure = "failed"
        except OSError:
            pass
    return failure


if os.name == "nt":
    from ctypes import wintypes as _wt

    class _GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort),
                    ("d", ctypes.c_ubyte * 8)]

    class _NOTIFYICONDATA(ctypes.Structure):
        _fields_ = [("cbSize", _wt.DWORD), ("hWnd", _wt.HWND), ("uID", _wt.UINT),
                    ("uFlags", _wt.UINT), ("uCallbackMessage", _wt.UINT), ("hIcon", _wt.HICON),
                    ("szTip", _wt.WCHAR * 128), ("dwState", _wt.DWORD), ("dwStateMask", _wt.DWORD),
                    ("szInfo", _wt.WCHAR * 256), ("uVersion", _wt.UINT),
                    ("szInfoTitle", _wt.WCHAR * 64), ("dwInfoFlags", _wt.DWORD),
                    ("guidItem", _GUID), ("hBalloonIcon", _wt.HICON)]


def _remove_tray_icons(pid):
    """Take this process's icon out of the system tray (else killing it leaves a
    'ghost' icon behind until you hover over it). Roblox uses icon id 1."""
    hwnds = []
    enum = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _):
        owner = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(owner))
        if owner.value == pid:
            cls = ctypes.create_unicode_buffer(64)
            ctypes.windll.user32.GetClassNameW(ctypes.c_void_p(hwnd), cls, 64)
            if cls.value == "SystrayIcon":
                hwnds.append(hwnd)
        return True

    ctypes.windll.user32.EnumWindows(enum(cb), None)
    notify = ctypes.windll.shell32.Shell_NotifyIconW
    notify.argtypes = [ctypes.c_ulong, ctypes.POINTER(_NOTIFYICONDATA)]
    for hwnd in hwnds:
        for icon_id in (1, 0, 2, 3):
            nid = _NOTIFYICONDATA(cbSize=ctypes.sizeof(_NOTIFYICONDATA), hWnd=hwnd, uID=icon_id)
            if notify(2, ctypes.byref(nid)):  # 2 = NIM_DELETE
                break


TRAY_CLASS = "NeverIdle.Tray"  # a second launch finds the running app's tray window by this


class TrayIcon(threading.Thread):
    """NeverIdle's own icon in the system tray, shown while the window is hidden there.
    Runs its own Win32 message loop; clicks reach the app through on_event("show"/"quit")."""
    WM_TRAY = 0x0400 + 20       # WM_USER + 20: the icon's mouse messages
    WM_SHOW_ICON = 0x8000 + 1   # WM_APP + n: requests from other threads / processes
    WM_HIDE_ICON = 0x8000 + 2
    WM_RESTORE = 0x8000 + 3     # sent by a second launch of NeverIdle

    def __init__(self, on_event):
        super().__init__(daemon=True)
        self.on_event = on_event
        self.hwnd = None
        self.shown = False
        self.ready = threading.Event()

    def show(self):
        self._post(self.WM_SHOW_ICON)

    def hide(self):
        self._post(self.WM_HIDE_ICON)

    def _post(self, msg):
        self.ready.wait(2)
        if self.hwnd:
            self.u32.PostMessageW(self.hwnd, msg, 0, 0)

    def run(self):
        try:
            self._run()
        finally:
            self.ready.set()

    def _run(self):
        wt = _wt
        u32 = self.u32 = ctypes.WinDLL("user32")  # own instance: its argtypes stay local
        s32 = ctypes.WinDLL("shell32")
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                        ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                        ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]

        u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u32.DefWindowProcW.restype = LRESULT
        u32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU,
                                        wt.HINSTANCE, wt.LPVOID]
        u32.CreateWindowExW.restype = wt.HWND
        u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
        u32.LoadImageW.restype = wt.HANDLE
        u32.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPVOID]
        u32.LoadIconW.restype = wt.HICON
        u32.CreatePopupMenu.restype = wt.HMENU
        u32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
        u32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       wt.HWND, wt.LPVOID]
        u32.DestroyMenu.argtypes = [wt.HMENU]
        u32.SetForegroundWindow.argtypes = [wt.HWND]
        u32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
        u32.RegisterWindowMessageW.restype = wt.UINT
        u32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
        u32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
        u32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
        s32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(_NOTIFYICONDATA)]
        s32.ExtractIconExW.argtypes = [wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.HICON),
                                       ctypes.POINTER(wt.HICON), wt.UINT]
        hinst = ctypes.windll.kernel32.GetModuleHandleW(None)

        size = u32.GetSystemMetrics(49)  # SM_CXSMICON
        hicon = None
        if APP_ICON.exists():
            hicon = u32.LoadImageW(None, str(APP_ICON), 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        if not hicon and FROZEN:
            small = wt.HICON()
            if s32.ExtractIconExW(sys.executable, 0, None, ctypes.byref(small), 1):
                hicon = small.value
        if not hicon:
            hicon = u32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION
        taskbar_created = u32.RegisterWindowMessageW("TaskbarCreated")  # Explorer restarted

        def nid(flags=0):
            d = _NOTIFYICONDATA(cbSize=ctypes.sizeof(_NOTIFYICONDATA), hWnd=self.hwnd, uID=1)
            d.uFlags = flags
            if flags:
                d.uCallbackMessage = self.WM_TRAY
                d.hIcon = hicon
                d.szTip = APP_TITLE
            return d

        def add():
            s32.Shell_NotifyIconW(0, ctypes.byref(nid(0x1 | 0x2 | 0x4)))  # NIM_ADD: message|icon|tip

        def remove():
            s32.Shell_NotifyIconW(2, ctypes.byref(nid()))  # NIM_DELETE

        def menu():
            m = u32.CreatePopupMenu()
            u32.AppendMenuW(m, 0, 1, f"Open {APP_TITLE}")
            u32.AppendMenuW(m, 0x800, 0, None)  # separator
            u32.AppendMenuW(m, 0, 2, "Quit")
            pt = wt.POINT()
            u32.GetCursorPos(ctypes.byref(pt))
            u32.SetForegroundWindow(self.hwnd)  # else the menu won't close on an outside click
            cmd = u32.TrackPopupMenu(m, 0x100 | 0x2 | 0x20, pt.x, pt.y, 0, self.hwnd, None)
            u32.PostMessageW(self.hwnd, 0, 0, 0)  # WM_NULL
            u32.DestroyMenu(m)
            if cmd == 1:
                self.on_event("show")
            elif cmd == 2:
                self.on_event("quit")

        def proc(hwnd, msg, wparam, lparam):
            try:
                if msg == self.WM_TRAY:
                    ev = lparam & 0xFFFF
                    if ev in (0x202, 0x203):  # left button up / double click
                        self.on_event("show")
                    elif ev in (0x205, 0x7B):  # right button up / context menu
                        menu()
                    return 0
                if msg == self.WM_SHOW_ICON:
                    if not self.shown:
                        add()
                        self.shown = True
                    return 0
                if msg == self.WM_HIDE_ICON:
                    if self.shown:
                        remove()
                        self.shown = False
                    return 0
                if msg == self.WM_RESTORE:
                    self.on_event("show")
                    return 0
                if msg == taskbar_created and self.shown:
                    add()
                    return 0
                if msg == 0x0002:  # WM_DESTROY
                    if self.shown:
                        remove()
                    u32.PostQuitMessage(0)
                    return 0
            except Exception:
                pass
            return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._proc = WNDPROC(proc)  # kept alive for as long as the window exists
        wc = WNDCLASSW(lpfnWndProc=self._proc, hInstance=hinst, lpszClassName=TRAY_CLASS)
        u32.RegisterClassW(ctypes.byref(wc))
        # a normal (never shown) window, not message-only: those miss "TaskbarCreated"
        self.hwnd = u32.CreateWindowExW(0, TRAY_CLASS, f"{APP_TITLE} Tray", 0, 0, 0, 0, 0,
                                        None, None, hinst, None)
        self.ready.set()
        if not self.hwnd:
            return
        msg = wt.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))

    def remove_now(self):
        """Take the icon away before the process ends (no ghost icon left behind)."""
        if self.hwnd and self.shown:
            d = _NOTIFYICONDATA(cbSize=ctypes.sizeof(_NOTIFYICONDATA), hWnd=self.hwnd, uID=1)
            ctypes.windll.shell32.Shell_NotifyIconW(2, ctypes.byref(d))
            self.shown = False


def clear_roblox_tray(min_age=15):
    """Close Roblox's idle '--launch-to-tray' background processes (no window, not in a
    game; each adds a tray icon and ~165 MB). Returns how many were closed.

    Roblox hands every new launch to the tray process it has on record. Killing THAT
    one while other Roblox windows are open leaves a dead record behind, and every new
    launch then fails. So while anything else runs, the recorded one is kept (one tray
    icon stays); when nothing else runs, all of them can go. Game windows (including a
    tray process that was handed a game) are never touched."""
    if os.name != "nt":
        return 0
    procs = _roblox_procs()
    closed = 0
    for exe in {p["exe"] for p in procs}:
        group = [p for p in procs if p["exe"] == exe]
        idle = [p for p in group if _idle_tray(p) and time.time() - p["started"] >= min_age]
        if not idle:
            continue
        if any(not _idle_tray(p) for p in group):  # games running on this install
            rec = tray_record(exe)
            if rec is None:
                continue  # can't tell which one Roblox relies on: leave them all
            idle = [p for p in idle if p["pid"] != rec[0]]
            if not rec[0] and len(idle) == len([p for p in group if _idle_tray(p)]):
                idle = idle[1:]  # nothing on record yet: keep one to be safe
        for p in idle:
            try:
                _remove_tray_icons(p["pid"])
            except Exception:
                pass
            kill(p["pid"])
            closed += 1
    return closed


def is_alive(pid):
    if not pid:
        return False
    try:
        p = psutil.Process(pid)
        return p.is_running() and is_player_process(p, p.name())
    except psutil.Error:
        return False


KILLED_PIDS = {}   # pid -> when we killed it, so the dots go offline right away
KILL_WAKE = []     # events to set after a kill (the presence watcher's)
KILL_GRACE_SEC = 180  # Roblox's presence API keeps saying "in game" for a while after a kill


def kill(pid):
    if not pid:
        return
    try:
        p = psutil.Process(pid)
        if not is_player_process(p, p.name()):
            return  # Windows gave a closed player's PID to another program
        p.kill()
    except psutil.Error:
        return
    mark_killed(pid)


def mark_killed(pid):
    KILLED_PIDS[pid] = time.time()
    for ev in KILL_WAKE:
        ev.set()


def all_players():
    """Kill All must also see players with unreadable command lines or missing account IDs."""
    for process in psutil.process_iter(["name"]):
        try:
            if is_player_process(process, process.info["name"]):
                yield process
        except psutil.Error:
            continue


def close_players():
    """Allow a short, bounded interval for an already-dispatched launch or tray handoff."""
    closed = set()
    deadline = time.monotonic() + 6
    quiet_until = min(deadline, max(time.monotonic() + 0.6, _last_dispatch + 6))
    while True:
        players = list(all_players())
        now = time.monotonic()
        if now >= deadline or (not players and now >= quiet_until):
            return len(closed), len(players)
        for process in players:
            try:
                _remove_tray_icons(process.pid)
            except Exception:
                pass
            try:
                # Keep the original Process object so psutil checks for PID reuse.
                process.kill()
            except psutil.Error:
                continue  # retry and report any survivors
            closed.add(process.pid)
            mark_killed(process.pid)
            quiet_until = max(quiet_until, now + 0.6)
        time.sleep(0.2)


# ------------------------------------------------------------------ FPS cap
# Roblox has no per-window frame rate setting any more (its fast flag for it stopped working
# in 2025, and the in-game cap is one setting shared by every window). So a capped window is
# paused and let go in turn, the way FPS limiter tools do it: paused most of each 1/cap s,
# then run for roughly one frame. Account caps apply even when the window has focus.
FPS_CAPS = (0, 5, 10, 15, 20, 30, 45, 60)  # 0 = no cap
FPS_RUN_SEC = 0.008                # how long it runs each cycle: it finishes the frame it was
#                                    waiting to draw (tested: 8 ms gives one frame per cycle)
_PROCESS_SUSPEND_RESUME = 0x0800
if os.name == "nt":
    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtSuspendProcess.argtypes = [ctypes.c_void_p]
    _ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
    _ntdll.NtSuspendProcess.restype = ctypes.c_long
    _ntdll.NtResumeProcess.restype = ctypes.c_long
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenProcess.restype = ctypes.c_void_p
    _k32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_ulong]
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]


def fps_cap_value(v):
    """A saved cap, made safe: one of FPS_CAPS (anything else is no cap)."""
    try:
        v = int(v or 0)
    except (TypeError, ValueError):
        return 0
    return v if v in FPS_CAPS else 0


def resume_all_roblox():
    """Let go of every Roblox window, in case the app was ended mid-pause last time
    (Task Manager, a crash). Harmless for windows that aren't paused."""
    for p in roblox_pids():
        h = _k32.OpenProcess(_PROCESS_SUSPEND_RESUME, False, p)
        if h:
            _ntdll.NtResumeProcess(h)
            _k32.CloseHandle(h)


class FpsLimiter:
    """One small thread per capped Roblox window. set() is given {pid: cap} every couple
    of seconds; windows that left it, or changed cap, are let go first."""

    def __init__(self):
        self.jobs = {}  # pid -> (cap, stop event, thread)

    def set(self, want):
        for pid, (cap, stop, thread) in list(self.jobs.items()):
            if want.get(pid) != cap or not thread.is_alive():
                stop.set()
                del self.jobs[pid]
        for pid, cap in want.items():
            if cap and pid not in self.jobs:
                stop = threading.Event()
                t = threading.Thread(target=self._run, args=(pid, cap, stop), daemon=True)
                self.jobs[pid] = (cap, stop, t)
                t.start()

    def stop_all(self):
        """Let every window run freely again (waits for each to be resumed)."""
        jobs, self.jobs = list(self.jobs.values()), {}
        for _cap, stop, _t in jobs:
            stop.set()
        for _cap, _stop, t in jobs:
            t.join(timeout=2)

    @staticmethod
    def _run(pid, cap, stop):
        h = _k32.OpenProcess(_PROCESS_SUSPEND_RESUME, False, pid)
        if not h:
            return
        paused = False
        hold = max(0.0, 1 / cap - FPS_RUN_SEC)
        try:
            while not stop.is_set():
                if _ntdll.NtSuspendProcess(h) != 0:
                    return  # the window closed
                paused = True
                time.sleep(hold)  # high resolution on Windows (Python 3.11+)
                _ntdll.NtResumeProcess(h)
                paused = False
                time.sleep(FPS_RUN_SEC)
        finally:
            if paused:
                _ntdll.NtResumeProcess(h)
            _k32.CloseHandle(h)


def internet_ok():
    """True if Roblox's site answers at all (any HTTP status counts)."""
    try:
        requests.head("https://www.roblox.com/", timeout=6)
        return True
    except requests.RequestException:
        return False


# -------------------------------------------------------------- Roblox version
ROBLOX_VERSIONS_DIR = _LOCAL / "Roblox" / "Versions"
CLIENT_VERSION_URL = "https://clientsettingscdn.roblox.com/v2/client-version/WindowsPlayer"
_live_version = {"at": float("-inf"), "val": None, "retry": 0}
_live_lock = threading.Lock()
VERSION_POLL_SECONDS = 5


def fetch_production_version():
    response = requests.get(CLIENT_VERSION_URL, timeout=8)
    response.raise_for_status()
    d = response.json()
    return d["clientVersionUpload"], d.get("version", "")


def live_roblox_version(max_age=600):
    """(version id, version number) Roblox currently serves, or None if unknown."""
    if not _live_lock.acquire(blocking=False):
        return _live_version["val"]
    try:
        now = time.monotonic()
        if now - _live_version["at"] < (_live_version["retry"] or max_age):
            return _live_version["val"]
        _live_version["at"] = now
        try:
            _live_version["val"] = fetch_production_version()
            _live_version["retry"] = 0
        except Exception:
            _live_version["retry"] = min(300, max(10, 2 * _live_version["retry"]))
    finally:
        _live_lock.release()
    return _live_version["val"]


class PlayerError(RuntimeError):
    """Safe to display: never include a launch URI or account ticket."""


class UnsafeRejoin(PlayerError):
    """Pause just this account before a launch could displace other players."""


class CheckFailed(UnsafeRejoin):
    """The build check couldn't be done right now. Nothing was found wrong: try it again."""


class InstallerConflict(UnsafeRejoin):
    """Roblox's installer got in the way of a launch that already went out."""


def last_game_build(uid):
    """Read actual game launches, not the channel requested by an update stub."""
    try:
        logs = sorted(LOG_DIR.glob("*_Player_?????_last.log"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        for path in logs:
            with path.open("rb") as f:
                text = f.read(256 * 1024).decode("latin1")
            if last_userid(text) != uid or not IN_GAME_RE.search(text):
                continue
            match = re.search(r"updaterFullPath: [^\r\n]*[\\/](version-[a-f0-9]{16})[\\/]", text, re.I)
            return match[1].lower() if match else None
    except OSError as exc:
        raise CheckFailed("Couldn't read Roblox's logs to check this account's build.") from exc
    return None


def protect_other_games(uid, settings, pids, replacing=()):
    others = set(pids).difference(replacing)
    if not others:
        return
    if not uid:
        raise CheckFailed("Couldn't look up this account on Roblox to check its build.")
    build = last_game_build(uid)
    if not build:
        raise UnsafeRejoin("No verified game build for this account. Launch it alone first to protect open games.")
    try:
        running = {Path(psutil.Process(pid).exe()).parent.name.lower() for pid in others}
    except (psutil.Error, OSError) as exc:
        raise CheckFailed("Couldn't check the open Roblox builds.") from exc
    selected = custom_player(settings)
    if running != {build} or (selected and selected.parent.name.lower() != build):
        raise UnsafeRejoin("This account's last Roblox build differs from the open or selected build. "
                           "Launch paused to prevent a forced update from closing other games.")
    if settings.get("roblox_version") != "custom":
        live = live_roblox_version(max_age=30)
        if not live:
            raise CheckFailed("Couldn't check which Roblox build is current.")
        if live[0] != build:
            raise UnsafeRejoin("Cannot confirm the open build is current. Launch paused to protect open games.")


def forced_update_since(since):
    for path in LOG_DIR.glob("*_Player_?????_last.log"):
        try:
            stat = path.stat()
            if getattr(stat, "st_birthtime", stat.st_ctime) >= since:
                with path.open("rb") as f:
                    if b"Update mode is chosen as FORCE" in f.read(256 * 1024):
                        return True
        except OSError:
            continue
    return False


_verified_players = {}
_player_lock = threading.Lock()


def verify_player_signature(player):
    """Check the publisher and client type before handing over any login ticket."""
    script = r"""
    $ErrorActionPreference = 'Stop'
    $exe = $env:NEVERIDLE_PLAYER
    $info = [Diagnostics.FileVersionInfo]::GetVersionInfo($exe)
    if ($info.FileDescription -ne 'Roblox Game Client' -or $info.ProductName -ne 'Roblox') { exit 2 }
    foreach ($file in @($exe, [IO.Path]::Combine([IO.Path]::GetDirectoryName($exe), 'RobloxPlayerBeta.dll'))) {
        $sig = Get-AuthenticodeSignature -LiteralPath $file
        if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.GetNameInfo('SimpleName', $false) -ne 'Roblox Corporation') { exit 3 }
    }
    """
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
                                env=dict(os.environ, NEVERIDLE_PLAYER=str(player)), timeout=20,
                                creationflags=subprocess.CREATE_NO_WINDOW,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PlayerError("Windows could not verify the Roblox player. Please try again.") from exc
    if result.returncode == 2:
        raise PlayerError("Choose the Roblox game client, not its setup or launcher.")
    if result.returncode:
        raise PlayerError("Choose an unmodified player and DLL signed by Roblox Corporation.")


def current_player(build):
    if not isinstance(build, str) or not re.fullmatch(r"version-[0-9a-fA-F]{16}", build):
        raise PlayerError("Select Current again to identify the production build.")
    path = ROBLOX_VERSIONS_DIR / build / "RobloxPlayerBeta.exe"
    if not path.is_file():
        raise PlayerError("This production build isn't installed. Update Roblox using Latest, then select Current again.")
    return verified_player(path)


def pin_current_player():
    try:
        build, _ = fetch_production_version()
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        raise PlayerError("Could not check the production version. Try Current again when online.") from exc
    current_player(build)
    return build


def custom_player(settings):
    if settings.get("roblox_version") == "current":
        return current_player(settings.get("roblox_current_build"))
    if settings.get("roblox_version") != "custom":
        return None
    raw = settings.get("roblox_player_path")
    if not raw or not isinstance(raw, str):
        raise PlayerError("Choose a Roblox player in Settings first.")
    return verified_player(Path(raw))


def verified_player(player):
    if not player.is_absolute() or player.drive.startswith("\\\\") or player.suffix.lower() != ".exe":
        raise PlayerError("Choose a local Roblox player EXE.")
    try:
        player = player.resolve(strict=True)
        if player.drive.startswith("\\\\") or not player.is_file():
            raise PlayerError("Choose a local Roblox player EXE.")
        dll = player.with_name("RobloxPlayerBeta.dll")
        if not dll.is_file() or not (player.parent / "content").is_dir():
            raise PlayerError("Choose the player inside a complete Roblox version folder with RobloxPlayerBeta.dll and content.")

        def identity():
            return tuple((st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                         for st in (player.stat(), dll.stat()))

        with _player_lock:
            stamp = identity()
            if _verified_players.get(player) != stamp:
                verify_player_signature(player)
                if identity() != stamp:
                    raise PlayerError("The selected Roblox player changed during verification. Try again.")
                _verified_players[player] = stamp
                _player_names.add(player.name.lower())
        return player
    except PlayerError:
        raise
    except (OSError, ValueError, RuntimeError) as exc:
        raise PlayerError("The selected player is missing or inaccessible. Select it again or choose Latest.") from exc


_last_dispatch = 0.0


CHANNEL_KEY = r"Software\ROBLOX Corporation\Environments\RobloxPlayer\Channel"


def reset_roblox_channel():
    """Put this PC's Roblox back on the normal version; returns the test channel it was on, if any.
    An account Roblox put in a test switches the whole PC to it, so the next player to start would
    force an update and close open games. Empty means normal."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CHANNEL_KEY, 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as k:
            channel = str(winreg.QueryValueEx(k, "www.roblox.com")[0])
            if channel.lower() in ("", "live", "production"):
                return ""
            winreg.SetValueEx(k, "www.roblox.com", 0, winreg.REG_SZ, "")
            return channel
    except FileNotFoundError:  # never set
        return ""
    except OSError as exc:
        raise CheckFailed("Couldn't switch Roblox back to its normal version before launching.") from exc


def launch_roblox(uri, settings, stop=None):
    global _last_dispatch
    player = custom_player(settings)
    if stop is not None and stop.is_set():
        return None, ""
    channel = reset_roblox_channel() if settings.get("roblox_version") == "current" else ""
    _last_dispatch = time.monotonic()
    if player is None:
        os.startfile(uri)
        return None, ""
    try:
        subprocess.Popen([str(player), uri], cwd=str(player.parent),
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    except OSError as exc:
        raise PlayerError("Windows could not start the selected Roblox player. Check the file in Settings.") from exc
    if settings.get("roblox_version") == "current":
        reset = f", after switching Roblox off the {channel} test version" if channel else ""
        return player, f"with Current ({player.parent.name}){reset}"
    return player, "with the custom Roblox player"


if os.name == "nt":
    _user32 = ctypes.WinDLL("user32")
    _EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    _user32.EnumWindows.argtypes = [_EnumProc, ctypes.c_void_p]
    _user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    _user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    _user32.IsHungAppWindow.argtypes = [ctypes.c_void_p]


def window_hung(pid):
    """True if every visible window of this process is 'Not Responding'."""
    if os.name != "nt" or not pid:
        return False
    states = []

    def cb(hwnd, _):
        owner = ctypes.c_ulong()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and _user32.IsWindowVisible(hwnd):
            states.append(bool(_user32.IsHungAppWindow(hwnd)))
        return True

    try:
        _user32.EnumWindows(_EnumProc(cb), None)
    except OSError:
        return False
    return bool(states) and all(states)


def find_log_for_pid(pid):
    try:
        for f in psutil.Process(pid).open_files():
            p = Path(f.path)
            if p.suffix.lower() == ".log" and "logs" in str(p.parent).lower():
                return p
    except psutil.Error:
        pass
    return None


def window_userid(pid):
    """The Roblox user ID a window is logged in as (from its log), or None if not known yet."""
    path = find_log_for_pid(pid)
    return log_userid(path) if path else None


_log_uids = {}  # log path -> (bytes read, end of what was read, last user ID)
_log_uids_lock = threading.Lock()


def log_userid(path):
    """The last user ID in a log. Only reads what was added since the last call."""
    with _log_uids_lock:
        pos, tail, uid = _log_uids.get(path, (0, b"", None))
        try:
            with open(path, "rb") as f:
                if f.seek(0, os.SEEK_END) < pos:
                    pos, tail, uid = 0, b"", None
                f.seek(pos)
                while chunk := f.read(LOG_CHUNK):
                    pos += len(chunk)
                    raw = tail + chunk
                    tail = raw[-LOG_OVERLAP:]
                    found = last_userid(SPAM_RE.sub(b"", raw).decode("latin1"))
                    uid = uid if found is None else found
        except OSError:
            return None
        _log_uids[path] = pos, tail, uid
        return uid


# ====================================================================== browser
# Each account gets its own Chrome profile (outside OneDrive so it isn't synced), so
# several accounts can be logged in side by side without touching your normal Chrome.
BROWSER_DIR = DATA_DIR / "browser"


def find_browser():
    """Chrome if installed, else Edge (same engine)."""
    try:
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as k:
                    path = winreg.QueryValue(k, None)
                if path and Path(path).exists():
                    return path
            except OSError:
                pass
    except ImportError:
        pass
    pf, pf86, local = (os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"))
    for p in (Path(pf) / "Google/Chrome/Application/chrome.exe",
              Path(pf86) / "Google/Chrome/Application/chrome.exe",
              Path(local) / "Google/Chrome/Application/chrome.exe",
              Path(pf86) / "Microsoft/Edge/Application/msedge.exe",
              Path(pf) / "Microsoft/Edge/Application/msedge.exe"):
        if p.exists():
            return str(p)
    return None


class DevTools:
    """Minimal Chrome DevTools connection (one page or the whole browser)."""

    def __init__(self, ws_url):
        try:
            import websocket  # pip install websocket-client
        except ImportError:
            raise RuntimeError("Run this first:  pip install websocket-client")
        self.ws = websocket.create_connection(ws_url, timeout=5, suppress_origin=True, redirect_limit=0, http_no_proxy=["127.0.0.1"])
        self.msg_id = 0

    def call(self, method, **params):
        self.msg_id += 1
        self.ws.send(json.dumps({"id": self.msg_id, "method": method, "params": params}))
        while True:
            reply = json.loads(self.ws.recv())
            if reply.get("id") == self.msg_id:
                if "error" in reply:
                    raise RuntimeError(reply["error"].get("message", "browser error"))
                return reply.get("result", {})

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


@contextmanager
def debug_browser(profile, url="about:blank", *, headless=False):
    """Only attach to the loopback listener owned by our new Chromium process."""
    exe = find_browser()
    if not exe:
        raise RuntimeError("Couldn't find Chrome or Edge.")
    profile.mkdir(parents=True, exist_ok=True)
    args = [exe, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check"]
    setup_args = ["--headless=new"] if headless else []
    proc = subprocess.Popen(args + setup_args + ["--remote-debugging-address=127.0.0.1",
                                    "--remote-debugging-port=0", url], close_fds=True)
    dt = None
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError("Close this account's browser window and try again.")
            try:
                port, path = (profile / "DevToolsActivePort").read_text("ascii").splitlines()
                if (port.isdecimal() and re.fullmatch(r"/devtools/browser/[a-fA-F0-9-]+", path)
                        and any(c.status == psutil.CONN_LISTEN and c.laddr == ("127.0.0.1", int(port))
                                for c in psutil.Process(proc.pid).net_connections("tcp"))):
                    dt = DevTools(f"ws://127.0.0.1:{port}{path}")
                    break
            except (OSError, ValueError, psutil.NoSuchProcess):
                pass
            time.sleep(0.2)
        if dt is None:
            raise RuntimeError("The browser didn't start.")
        yield dt, args
    finally:
        if dt:
            try:
                dt.call("Browser.close")
            except Exception:
                pass  # Chromium may disconnect before acknowledging the close.
            dt.close()
        try:
            proc.wait(timeout=5 if dt else 0)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=5)


def open_browser_as(acc):
    with debug_browser(BROWSER_DIR / acc["id"], headless=True) as (dt, args):
        dt.call("Storage.setCookies", cookies=[{
            "name": ".ROBLOSECURITY", "value": acc["cookie"], "domain": ".roblox.com",
            "path": "/", "secure": True, "httpOnly": True, "expires": time.time() + 365 * 86400}])
    subprocess.Popen(args + ["https://www.roblox.com/home"], close_fds=True)


def login_with_browser(acc_id, cancelled, timeout=15 * 60):
    with debug_browser(BROWSER_DIR / acc_id, "https://www.roblox.com/login") as (dt, _):
        deadline = time.monotonic() + timeout
        tried = set()
        while time.monotonic() < deadline and not cancelled.wait(1):
            try:
                cookies = dt.call("Storage.getCookies")["cookies"]
            except Exception:
                return None
            cookie = next((c["value"] for c in cookies if c["name"] == ".ROBLOSECURITY"
                           and c["domain"] in (".roblox.com", "www.roblox.com")), None)
            if cookie and cookie not in tried:
                tried.add(cookie)
                try:
                    return cookie, get_user(cookie)["name"]
                except requests.RequestException:
                    continue
    return None


def remove_browser_profile(acc_id):
    import shutil
    shutil.rmtree(BROWSER_DIR / acc_id, ignore_errors=True)


# ========================================================================= remote
# Remote: watch and control NeverIdle from a phone, anywhere. The app keeps one outgoing
# WebSocket to the relay (remote/relay.py, hosted at REMOTE_RELAY), which also serves the
# Remote page. Nothing listens on this PC. The page and the app encrypt everything with
# AES-256-GCM with a key per paired device, agreed at pairing, so the relay can't read or
# fake anything it passes along.
ICON_PATH = "/icon.png?v=2"  # bump v when the logo changes (Discord caches images by address)
REMOTE_RELAY = "https://neveridle-remote.onrender.com"  # where remote/relay.py runs ("relay" in config overrides)
PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I to mix up
PAIR_SECONDS = 120


def b64u(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def relay_origin(url):
    url = url.rstrip("/")
    if not re.fullmatch(r"https://(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?", url):
        raise ValueError("Remote requires an HTTPS relay origin.")
    parsed = urlparse(url)
    if not parsed.hostname or parsed.port == 0:
        raise ValueError("Invalid relay host or port.")
    return url


class WebView:
    """Remote: a live mirror of the app on paired phones, through the relay. It reads the
    very same data the app's own screens use (account rows and statistics).
    New devices get Control. Previously restricted devices require a local grant.
    Commands run on the Tk thread. Cookies, private server links and webhook URLs
    stay on the desktop.

    Pairing (see remote/relay.py): the PC opens an 8-character code; the phone that enters
    it sends a commitment to its ECDH P-256 key, gets the PC's key, then reveals its own.
    Both sides prove possession of the key derived from the code and ECDH secret."""

    SELECTION = {"launch_selected", "toggle_selected", "kill_selected", "browser", "remove", "edit", "edit_pc", "order"}
    COMMANDS = SELECTION | {"save_positions", "deploy_positions", "hide_names", "add", "login",
                            "settings", "discord", "preferences", "alerts", "start", "stop", "rejoin_all", "close_all", "rejoin", "toggle", "close"}
    NEEDS_ACCOUNT = {"rejoin", "toggle", "close"}

    def __init__(self, app, relay, token):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # pip install cryptography
        self.AESGCM = AESGCM
        self.monitor = None
        self.app, self.relay = app, relay_origin(relay)
        self.token = token
        self.room = hashlib.sha256(token.encode()).hexdigest()[:32]
        self.stop_evt = threading.Event()
        self.ws = None
        self.connected = False
        self.seen = {}  # command id -> time, so a replayed command does nothing
        self.ciphers = {}  # device id -> (key, AESGCM)
        self.last_seen = {}  # device id -> time it last asked for anything
        self.pairing = None  # the open pairing, if any (see open_pairing)

    # ------------------------------------------------------------ helpers
    def send(self, obj):
        ws = self.ws
        if ws is None or not self.connected:
            return False
        try:
            ws.send(obj if isinstance(obj, str) else json.dumps(obj))  # websocket-client locks sends
            return True
        except Exception:
            return False

    def device(self, dev_id):
        with self.app.lock:
            for d in self.app.cfg["web"]["devices"]:
                if d["id"] == dev_id:
                    return dict(d)
        return None

    def cipher(self, dev):
        c = self.ciphers.get(dev["id"])
        if not c or c[0] != dev["key"]:
            c = self.ciphers[dev["id"]] = (dev["key"], self.AESGCM(unb64u(dev["key"])))
        return c[1]

    def aad(self, dev_id, way):
        return f"neveridle|{self.room}|{dev_id}|{way}".encode()

    def state(self, control=False):
        app = self.app
        accounts = []
        for a in app.snapshot_accounts():
            status = app.row_status(a)
            accounts.append({
                "id": a["id"], "name": app.shown_name(a["name"]), "enabled": a["enabled"],
                "game": app.game_server_label(a), "tag": status_tag(status),
                "runtime": app.runtime_text(a["id"]), "pid": app.display_pid(app.shown_pid(a["id"])) or None,
                "presence": app.presence.get(a["id"], "offline")})
            if control:
                accounts[-1].update(maximized=a.get("fullscreen", False), fps=a.get("fps_cap", 0))
        summary, per_account = app.stats_summary()
        settings = app.get_settings()
        return {"running": app.engine is not None,
                "control": control, "desktop": True, "fastDots": True, "hidden": app.cfg["hide_usernames"],
                "preferences": {"interval": settings["check_interval_sec"],
                                "gap": settings["seconds_between_launches"],
                                "auto": bool(settings.get("auto_start")),
                                "tray": bool(settings.get("close_to_tray")),
                                "version": settings.get("roblox_version", "newest"),
                                "customAvailable": bool(settings.get("roblox_player_path")),
                                "currentAvailable": bool(settings.get("roblox_current_build")),
                                "caps": FPS_CAPS,
                                "alerts": {key: [spec[0], app.cfg["discord"]["events"][key]]
                                           for key, spec in ALERT_KINDS.items()}} if control else {},
                "bar": app.bar.cget("text"), "accounts": accounts,
                "stats": [{"key": k, "label": label, "color": c, "value": summary[k][0], "sub": summary[k][1]}
                          for k, label, c in app.STATS_LABELS],
                "stats_rows": per_account, "logs": []}  # Older web clients expect an array.

    def handle(self, req, dev):
        """One decrypted request from a paired device -> (status, body)."""
        control = dev.get("role") == "control"
        op = req.get("op")
        if op == "dots":
            return 200, {"dots": {a["id"]: self.app.presence.get(a["id"], "offline")
                                  for a in self.app.snapshot_accounts()}}
        if op == "state":
            try:
                data = self.state(control=control)
                if req.get("monitor") is True:
                    now = time.monotonic()
                    start = self.monitor is None or now >= self.monitor.idle_deadline
                    if start:
                        self.monitor = ResourceMonitor()
                    self.monitor.idle_deadline = now + 10
                    if start:
                        self.monitor.start()
                    data["monitor"] = self.app.monitor_summary(self.monitor)
                return 200, data
            except Exception:  # never kill the page over one bad read (no details: paths)
                return 500, {"error": "the app couldn't read its state"}
        if op != "cmd":
            return 400, {"error": "unknown request"}
        if not control:
            return 403, {"error": "This device is View only. Give it Control in the app: Settings → Remote → Devices."}
        # a command must be fresh and new: the relay can't read one, but it could resend it
        now, rid = time.time(), str(req.get("id", ""))
        try:
            ts = float(req.get("ts", 0))
        except (TypeError, ValueError):
            ts = 0
        self.seen = {k: t for k, t in self.seen.items() if now - t < 900}
        if abs(now - ts) > 600:
            return 400, {"error": "Your phone's clock is off, so the PC ignored that."}
        if not rid or rid in self.seen:
            return 400, {"error": "already done"}
        self.seen[rid] = now
        cmd, acc_id = str(req.get("cmd", "")), str(req.get("acc", ""))
        if cmd not in self.COMMANDS:
            return 400, {"error": "unknown command"}
        if cmd in self.NEEDS_ACCOUNT and not any(a["id"] == acc_id for a in self.app.snapshot_accounts()):
            return 404, {"error": "no such account"}
        if cmd in self.SELECTION:
            ids = req.get("ids")
            valid = {a["id"] for a in self.app.snapshot_accounts()}
            if (not isinstance(ids, list) or not ids or len(ids) > len(valid)
                    or not all(isinstance(i, str) and i in valid for i in ids)
                    or len(set(ids)) != len(ids) or (cmd in ("edit", "edit_pc") and len(ids) != 1)
                    or (cmd == "order" and set(ids) != valid)):
                return 400, {"error": "Select valid accounts."}
            acc_id = ids
        options = req.get("options", {})
        if not isinstance(options, dict) or not self.valid_options(cmd, options):
            return 400, {"error": "Invalid settings."}
        if cmd == "preferences" and options["version"] == "current" and not self.app.get_settings().get("roblox_current_build"):
            return 400, {"error": "Select Current on the PC first."}
        if cmd == "preferences" and options["version"] == "custom" and not self.app.get_settings().get("roblox_player_path"):
            return 400, {"error": "Select the Custom player on the PC first."}
        self.app.post("web_cmd", cmd, acc_id, dev.get("name", "Remote"), options, dev["id"])
        return 200, {"ok": True}

    @staticmethod
    def valid_options(cmd, opts):
        if cmd == "edit":
            return (type(opts.get("maximized")) is bool and type(opts.get("fps")) is int
                    and opts["fps"] in FPS_CAPS)
        if cmd == "preferences":
            return (type(opts.get("interval")) is int and 5 <= opts["interval"] <= 300
                    and type(opts.get("gap")) is int and MIN_LAUNCH_GAP <= opts["gap"] <= 120
                    and opts.get("version") in ("current", "newest", "custom")
                    and type(opts.get("auto")) is bool and type(opts.get("tray")) is bool)
        if cmd == "alerts":
            return opts.keys() == ALERT_KINDS.keys() and all(type(v) is bool for v in opts.values())
        return not opts

    # ------------------------------------------------------------ pairing
    @staticmethod
    def pairing_secret(code):
        """(what the relay sees, what goes into the key). The code is short, so both are made
        slow to guess it from. The Remote page does the same in pairSecret()."""
        slow = hashlib.pbkdf2_hmac("sha256", code.encode(), b"neveridle-pair-v2", 600_000)
        return (hashlib.sha256(b"lookup|" + slow).hexdigest().upper(),
                "neveridle-pair-v2|" + hashlib.sha256(b"key|" + slow).hexdigest())

    def open_pairing(self):
        """A new 8-character code, valid 120 s. Returns it. Sent to the relay now, or as
        soon as the connection is up."""
        code = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(8))
        lookup, label = self.pairing_secret(code)
        self.pairing = {"code": code, "label": label, "lookup": lookup, "until": time.time() + PAIR_SECONDS,
                        "cid": None, "stage": "open"}
        self.send({"pair_open": lookup})
        return code

    def close_pairing(self):
        p, self.pairing = self.pairing, None
        if p and p["stage"] in ("open", "joined"):
            self.send({"pair_close": True})

    def pair_send(self, p, obj):
        self.send({"to": p["cid"], "d": "p." + b64u(json.dumps(obj).encode())})

    def on_pair(self, cid, body):
        """A pairing frame from the phone that entered our code."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        p = self.pairing
        if not p or p["cid"] != cid or time.time() >= p["until"]:
            return
        try:
            m = json.loads(unb64u(body))
            if m.get("t") == "hello" and p["stage"] == "joined":
                p["commit"] = unb64u(str(m["commit"]))
                p["name"] = re.sub(r"[\x00-\x1f]", "", str(m.get("name") or "Device"))[:40] or "Device"
                if m.get("usePcName") is True:
                    p["name"] = socket.gethostname()[:40]
                p["priv"] = ec.generate_private_key(ec.SECP256R1())
                p["pub"] = p["priv"].public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
                p["nonce"] = secrets.token_bytes(16)
                p["stage"] = "hello"
                self.pair_send(p, {"t": "pc", "proof": True, "pub": b64u(p["pub"]), "nonce": b64u(p["nonce"])})
            elif m.get("t") == "reveal" and p["stage"] == "hello":
                phone_pub, phone_nonce = unb64u(str(m["pub"])), unb64u(str(m["nonce"]))
                if not hmac.compare_digest(hashlib.sha256(phone_pub + phone_nonce).digest(), p["commit"]):
                    raise ValueError("commitment doesn't match")
                peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone_pub)
                shared = p["priv"].exchange(ec.ECDH(), peer)
                salt = hashlib.sha256(p["label"].encode() + phone_pub + p["pub"]
                                      + phone_nonce + p["nonce"]).digest()

                key = HKDF(hashes.SHA256(), 32, salt, b"neveridle device key").derive(shared)
                expected = hmac.new(key, b"neveridle pair client", hashlib.sha256).digest()
                if not hmac.compare_digest(expected, unb64u(str(m["proof"]))):
                    raise ValueError("Invalid pairing proof")
                p["key"], p["stage"] = key, "verified"
                self.app.post("remote_pair", "verified", cid)
        except Exception:
            self.pair_send(p, {"t": "bad"})
            self.pairing = None
            self.app.post("remote_pair", "failed", "The pairing didn't work. Make a new code and try again.")

    def finish_pairing(self, cid):
        """Save a verified, still-current pairing on the Tk thread."""
        p = self.pairing
        if not p or p["cid"] != cid or p["stage"] != "verified" or time.time() >= p["until"]:
            return None
        self.pairing = None
        dev = {"id": secrets.token_hex(8), "name": p["name"], "key": b64u(p["key"]), "role": "control",
               "added": time.time()}
        mac = hmac.new(p["key"], f"ok|{self.room}|{dev['id']}".encode(), hashlib.sha256).digest()
        with self.app.lock:
            self.app.cfg["web"]["devices"].append(dev)
        self.app.persist()
        self.pair_send(p, {"t": "ok", "room": self.room, "dev": dev["id"], "mac": b64u(mac),
                           "pc": socket.gethostname()[:40]})
        return dev

    # ------------------------------------------------------------ frames
    def on_frame(self, text):
        if not text.startswith("{"):
            return  # "pong"
        try:
            frame = json.loads(text)
        except ValueError:
            return
        if frame.get("sys") == "joined":
            p = self.pairing
            if p and p["stage"] == "open" and time.time() < p["until"]:
                p["cid"], p["stage"] = str(frame.get("cid")), "joined"
                self.app.post("remote_pair", "joined")
            return
        if frame.get("sys") == "left":
            p = self.pairing
            if p and p["cid"] == frame.get("cid") and p["stage"] in ("joined", "hello", "verified"):
                self.pairing = None
                self.app.post("remote_pair", "failed", "The phone left before pairing was done.")
            return
        if frame.get("sys") == "pair_open":
            if not frame.get("ok") and self.pairing and self.pairing["stage"] == "open":
                self.app.post("remote_pair", "code", self.open_pairing())  # code taken: another
            return
        sender, data = str(frame.get("from", "")), str(frame.get("d", ""))
        if data.startswith("p."):
            self.on_pair(sender, data[2:])
            return
        dev_id, _, blob = data.partition(".")
        dev = self.device(dev_id)
        if not dev:
            self.send({"to": sender, "d": "revoked"})  # removed here (or never paired)
            return
        try:
            raw = unb64u(blob)
            req = json.loads(self.cipher(dev).decrypt(raw[:12], raw[12:], self.aad(dev_id, "p2c")))
            if not isinstance(req, dict):
                return
        except Exception:
            return  # not really from that device: say nothing
        self.last_seen[dev_id] = time.time()
        status, body = self.handle(req, dev)
        iv = secrets.token_bytes(12)
        out = json.dumps({"id": req.get("id"), "status": status, "body": body}).encode()
        self.send({"to": sender, "d": b64u(iv + self.cipher(dev).encrypt(iv, out, self.aad(dev_id, "c2p")))})

    # ------------------------------------------------------------ connection
    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        import websocket  # pip install websocket-client
        ws_url = (self.relay.replace("https://", "wss://", 1)
                  + f"/ws?role=pc&room={self.room}")
        wait, said_down = 2, False
        while not self.stop_evt.is_set():
            try:
                # a free Render server sleeps when idle and takes up to a minute to wake up
                self.ws = websocket.create_connection(
                    ws_url, timeout=60, redirect_limit=0, header=[f"Authorization: Bearer {self.token}"])
                self.ws.settimeout(25)
                self.connected, wait = True, 2
                if said_down:
                    self.app.post("log", "Remote is connected again.", None, "success")
                said_down = False
                p = self.pairing
                if p and p["stage"] == "open" and time.time() < p["until"]:
                    self.send({"pair_open": p["lookup"]})  # a pairing opened while offline
                last_ping = time.time()
                while not self.stop_evt.is_set():
                    try:
                        text = self.ws.recv()
                    except websocket.WebSocketTimeoutException:
                        text = None
                    if text:
                        self.on_frame(text)
                    elif text == "":  # closed by the relay
                        break
                    if time.time() - last_ping > 20:
                        self.ws.send("ping")
                        last_ping = time.time()
            except Exception as e:
                if self.stop_evt.is_set():
                    break
                if not said_down:
                    self.app.post("log", f"Remote can't reach its server ({type(e).__name__}) - "
                                         "it keeps trying.", None, "warning")
                    said_down = True
            finally:
                self.connected = False
                try:
                    self.ws and self.ws.close()
                except Exception:
                    pass
            self.stop_evt.wait(wait)
            wait = min(wait * 2, 60)

    def stop(self):
        self.stop_evt.set()
        if self.monitor:
            self.monitor.stop()
        try:
            self.ws and self.ws.close()
        except Exception:
            pass


# ==================================================================== statistics
STATS_PATH = DATA_DIR / "stats.json"
STATS_KEEP_DAYS = 30


def fmt_dur(secs, seconds=False):
    """6h 24m / 1d 3h / 12m / <1m. seconds=True: 23s / 1m 05s (for short times)."""
    secs = max(0, int(secs))
    d, rest = divmod(secs, 86400)
    h, rest = divmod(rest, 3600)
    m, sec = divmod(rest, 60)
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m:02d}m"
    if seconds:
        return f"{m}m {sec:02d}s" if m else f"{sec}s"
    return f"{m}m" if m else "<1m"


def fmt_ago(ts):
    if not ts:
        return "never"
    secs = time.time() - ts
    if secs < 60:
        return "just now"
    return fmt_dur(secs) + " ago"


def fmt_pct(up, expected):
    return f"{100 * up / expected:.1f}%" if expected >= 30 else "—"


class StatsStore:
    """Per-account statistics, kept in their own file (not config.json) for 30 days.
    days[date][account id] = play (s in game), expected (s auto-rejoin wanted it in game),
    up (s of expected it really was), ok / fail (rejoins), rec (total recovery seconds).
    All-time: longest uninterrupted in-game stretch and last disconnect per account."""

    def __init__(self, path=STATS_PATH):
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(self.data, dict):
                raise ValueError
        except (OSError, ValueError):
            self.data = {}
        for k in ("days", "longest", "last_dc"):
            self.data.setdefault(k, {})
        self.dirty = False

    @staticmethod
    def today():
        return time.strftime("%Y-%m-%d")

    def day(self, acc_id, date=None):
        d = self.data["days"].setdefault(date or self.today(), {})
        return d.setdefault(acc_id, {"play": 0.0, "expected": 0.0, "up": 0.0,
                                     "ok": 0, "fail": 0, "rec": 0.0})

    def add_time(self, acc_id, play, expected, up):
        if play or expected:
            row = self.day(acc_id)
            row["play"] += play
            row["expected"] += expected
            row["up"] += up
            self.dirty = True

    def longest_at_least(self, acc_id, secs):
        if secs > self.data["longest"].get(acc_id, 0):
            self.data["longest"][acc_id] = secs
            self.dirty = True

    def disconnect(self, acc_id):
        self.data["last_dc"][acc_id] = time.time()
        self.dirty = True

    def rejoined(self, acc_id, recovery):
        row = self.day(acc_id)
        row["ok"] += 1
        row["rec"] += recovery
        self.dirty = True

    def failed(self, acc_id):
        self.day(acc_id)["fail"] += 1
        self.dirty = True

    def reset(self):
        self.data = {"days": {}, "longest": {}, "last_dc": {}}
        self.dirty = True
        self.save()

    def save(self):
        if not self.dirty:
            return
        cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - STATS_KEEP_DAYS * 86400))
        self.data["days"] = {d: v for d, v in self.data["days"].items() if d >= cutoff}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(self.data), encoding="utf-8")
            os.replace(tmp, self.path)
            self.dirty = False
        except OSError:
            pass


# ======================================================================= engine
class Engine(threading.Thread):
    """Background worker: launches accounts and keeps them in game. With auto (auto-rejoin) it
    never stops by itself: a problem only delays the next launch. Without it, it's one batch."""

    def __init__(self, app, auto=False):
        super().__init__(daemon=True)
        self.app = app
        self.auto = auto
        self.losses, self.lost_at, self.lost_launch = 0, 0.0, None
        self.hold_until = 0.0  # no new launches before this time
        self.stop_evt = threading.Event()
        self.cmds = queue.Queue()
        self.wake = threading.Event()
        self.notice_lock = threading.Lock()
        self.pending = set()
        self.state = {}
        self.others = {}  # pid -> log scan state for windows not tied to an account
        self.last_protected_launch = None
        self.launch_anyway = False  # the user accepted the risk: skip the build check

    # -- helpers
    def st(self, acc_id):
        return self.state.setdefault(acc_id, {
            "pid": None, "log_path": None, "log_pos": 0,
            "next_try": 0.0, "fails": 0, "force": False,
            "hung": 0, "offline": False, "in_game": False, "launched_at": 0.0,
            "uid": None,
            "down": False,      # disconnected and not back in game yet (for statistics)
            "awaiting": False})  # a rejoin attempt for that disconnect is under way

    def account_uid(self, acc, st):
        if not st["uid"]:
            try:
                st["uid"] = int(get_user(acc["cookie"])["id"])
                st["expired"] = False
            except Exception as exc:
                st["expired"] = isinstance(exc, CookieExpired)
                return None
        return st["uid"]

    def launch_uid(self, acc, st):
        """account_uid for a launch: a refused login is its own problem, not a build risk."""
        uid = self.account_uid(acc, st)
        if not uid and st.get("expired"):
            raise CookieExpired("Cookie is invalid or expired.")
        return uid

    def close_duplicates(self, acc, st):
        """Close every other Roblox window logged into this account. Two windows on one
        account kick each other ("joined a game from another device") forever."""
        uid = self.account_uid(acc, st)
        if not uid:
            return
        closed = [pid for pid in roblox_pids() if window_userid(pid) == uid]
        for pid in closed:
            kill(pid)
            self.log(f"Closed another window logged into this account (PID {pid}).", acc["name"], "warning")
        if closed:
            self.wait(2)

    def find_account_window(self, acc, st):
        """A running Roblox window logged into this account that no other account is
        tracking, or None. Prefers one with a game window over a bare process."""
        uid = self.account_uid(acc, st)
        if not uid:
            return None
        taken = {s["pid"] for s in self.state.values() if s is not st and s["pid"]}
        procs = [p for p in _roblox_procs() if not _idle_tray(p) and p["pid"] not in taken]
        procs.sort(key=lambda p: not p["game"])
        for p in procs:
            if is_alive(p["pid"]) and window_userid(p["pid"]) == uid:
                return p["pid"]
        return None

    STUB_GRACE_SEC = 20  # a new process with no game window this long is taken as the game

    def wait_for_installer(self, acc, settings, retry=False):
        """Allow delayed background updates and installer process handoffs to settle."""
        now = time.monotonic()
        deadline = now + settings["launch_timeout_sec"]
        quiet_until = now + 2 if retry else now
        # Background updates have started six seconds after a pinned launch.
        if settings.get("roblox_version") == "current" and _last_dispatch:
            quiet_until = max(quiet_until, _last_dispatch + 8)
        announced = False
        was_busy = False
        while not self.stop_evt.is_set():
            now = time.monotonic()
            busy = installer_running()
            if busy or was_busy:
                quiet_until = max(quiet_until, now + 2)
            was_busy = busy
            if busy:
                if not announced and self.app:
                    self.log("Waiting for the Roblox installer to finish.", acc["name"], "info")
                    announced = True
            if now >= quiet_until:
                return True
            if now >= deadline:
                raise TimeoutError("Roblox installer is still busy")
            self.wait(min(0.5, quiet_until - now))
        return False

    def dispatch_game(self, acc, st, settings):
        """Shared by Launch Selected and auto-rejoin. Never close windows on a retry."""
        for attempt in range(2):
            for refresh in range(2):
                if not self.wait_for_installer(acc, settings, retry=bool(attempt or refresh)):
                    return None, ""
                if attempt and st.get("uid"):
                    pid = self.find_account_window(acc, st)
                    if pid:
                        st["pid"] = pid
                        return None, "in the existing Roblox window"
                before = roblox_pids()
                if not self.launch_anyway:
                    protect_other_games(st.get("uid"), settings, before)
                ticket = get_auth_ticket(acc["cookie"])
                ready = roblox_pids()
                if ready != before:
                    if not self.launch_anyway:
                        protect_other_games(st.get("uid"), settings, ready)
                    before = ready
                if not installer_running():
                    break
            else:
                raise TimeoutError("Roblox installer restarted during launch")
            started = time.time()
            uri = build_launch_uri(ticket, acc["place_id"], acc.get("link_code", ""))
            self.check_recent_launch()
            if before:
                self.last_protected_launch = (before, started)
            player, note = launch_roblox(uri, settings, self.stop_evt)
            if self.stop_evt.is_set():
                return None, ""
            if note and self.app:
                self.log(f"Launching {note}.", acc["name"], "info")
            st["pid"] = self.pick_launched(acc, st, before, started + settings["launch_timeout_sec"],
                                           since=started)
            self.check_launch_safety(before, started)
            if player and st["pid"] and self.app:
                try:
                    redirected = Path(psutil.Process(st["pid"]).exe()) != player
                except (psutil.Error, ValueError):
                    redirected = False
                if redirected:
                    self.app.post("client_change", acc["name"], "Roblox redirected the launch to another player.")
            if before and not st["pid"] and st.get("update_failed") == "busy":
                raise InstallerConflict("Roblox installer conflict.")
            if st["pid"] or self.stop_evt.is_set() or st.get("update_failed") != "busy" or attempt:
                return player, note
            if self.app:
                self.log("Roblox installers overlapped. Waiting to retry once.", acc["name"], "retry")

    def check_recent_launch(self):
        # An installer can close other players after the new window first appears.
        if self.last_protected_launch:
            before, started = self.last_protected_launch
            if time.time() - started <= 60:
                self.check_launch_safety(before, started)
            else:
                self.last_protected_launch = None

    def check_launch_safety(self, before, since):
        if not before or since is None:
            return
        forced = forced_update_since(since)
        if forced or (len(before) >= 2 and not any(is_alive(p) for p in before)):
            if self.auto:
                self.delay_launches(forced, since)
                return
            self.stop_evt.set()
            if self.app:
                reason = "Roblox forced an update" if forced else "All previous Roblox players closed"
                self.app.post("client_change", None, f"{reason}. NeverIdle stopped the remaining launches.")
            raise PlayerError("Roblox requested a forced update or closed the existing players. "
                              "Stopped the remaining launches to prevent a retry loop.")

    def delay_launches(self, forced, since):
        """Roblox closed the other games. Rejoin them, but wait longer each time it happens again,
        so launches that close each other can't loop quickly."""
        if self.lost_launch == since:  # this launch was already counted
            return
        now = time.time()
        self.losses = self.losses + 1 if now - self.lost_at < 1200 else 1
        self.lost_launch, self.lost_at = since, now
        delay = min(60 * (self.losses if forced else self.losses - 1), 600)
        self.hold_until = now + delay
        reason = "Roblox forced an update" if forced else "All previous Roblox players closed"
        then = f"Auto-rejoin stays on and launches again in {fmt_dur(delay, seconds=True)}" if delay else "Rejoining them"
        self.app.post("client_change", None, f"{reason}. {then}.")

    def pick_launched(self, acc, st, before, deadline, since=None):
        """The process that ended up running this launch's game, or None.

        Roblox often hands the launch to its tray process: the process we started is a
        stub that hands off and exits, sometimes only after several seconds. So take the
        new process that opens a game window (and, once its log says who it is, is logged
        into this account). A new process without a game window is only accepted if it is
        still the only one after STUB_GRACE_SEC (e.g. the window class couldn't be read).
        Gives up early, setting st["update_failed"], if Roblox's installer fails after `since`."""
        uid = st.get("uid")
        first_seen = {}  # pid -> when it showed up
        st["update_failed"] = False
        while time.time() < deadline and not self.stop_evt.is_set():
            now = time.time()
            self.check_launch_safety(before, since)
            procs = [p for p in _roblox_procs()
                     if not _idle_tray(p) and p["pid"] not in before and is_alive(p["pid"])]
            for p in procs:
                first_seen.setdefault(p["pid"], now)
            games = []
            for p in procs:
                if not p["game"]:
                    continue
                who = window_userid(p["pid"]) if uid else None
                if who is not None and who != uid:
                    continue  # another account's window
                games.append((who != uid, p["pid"]))  # logged-in-as-us first
            if games:
                pid = min(games)[1]
                if self.wait(1):
                    return None
                if is_alive(pid):
                    who = window_userid(pid) if uid else None
                    if (uid and who == uid) or (who is None and not installer_running()):
                        return pid
            settled = [p["pid"] for p in procs if now - first_seen[p["pid"]] >= self.STUB_GRACE_SEC
                       and (not uid or window_userid(p["pid"]) in (None, uid))]
            if since is not None:
                st["update_failed"] = installer_failure(since)
                if st["update_failed"]:
                    return None
            if settled and not installer_running():
                return min(settled)
            if self.wait(1):
                return None
        return None

    def launch_log_start(self, st):
        """Where in the window's log this launch begins. A tray process that was handed
        the game has an older session (home-page stages, maybe a disconnect) earlier in
        its log; reading that would make check() close a fine window. So start at this
        account's last login line. A fresh process: from the start."""
        if not st["log_path"] or not st.get("uid"):
            return 0
        login = re.compile(rb"\buserid:%d\b" % st["uid"], re.IGNORECASE)
        start, pos, tail = 0, 0, b""
        try:
            with open(st["log_path"], "rb") as f:
                while chunk := f.read(LOG_CHUNK):
                    raw = tail + chunk
                    if login.search(SPAM_RE.sub(b"", raw)):
                        for m in login.finditer(raw):
                            start = pos - len(tail) + m.start()
                    pos += len(chunk)
                    tail = raw[-LOG_OVERLAP:]
        except OSError:
            return 0
        return start

    def managed_uids(self):
        """Roblox user IDs of the enabled accounts in this app (the only windows it may close)."""
        uids = set()
        for acc in self.app.snapshot_accounts():
            if acc["enabled"]:
                uid = self.account_uid(acc, self.st(acc["id"]))
                if uid:
                    uids.add(uid)
        return uids

    def close_dead_windows(self):
        """Close Roblox windows this app isn't watching that are stuck on a
        'Disconnected' / error screen (e.g. left over from an earlier run, or a window
        whose rejoin opened a new one). Only windows logged into an enabled account in
        this app: your own play, disabled accounts and other accounts are left alone."""
        tracked = {s["pid"] for s in self.state.values() if s["pid"]}
        managed = self.managed_uids()
        patterns = self.app.patterns()
        pids = roblox_pids()
        for pid in list(self.others):
            if pid not in pids:
                del self.others[pid]
        for pid in pids - tracked:
            info = self.others.get(pid)
            if not info:
                path = find_log_for_pid(pid)
                if not path:
                    continue
                info = self.others[pid] = new_log_info(path)
            try:
                PresenceWatcher.update_log(info, patterns)
            except OSError:
                continue
            # it disconnected after the last time it joined a game -> dead window
            if info["dc"] > info["join"] and info["uid"] in managed:
                kill(pid)
                self.others.pop(pid, None)
                self.log(f"Closed a disconnected Roblox window (PID {pid}).", level="warning")

    def status(self, acc_id, text, pid="keep"):
        self.app.post("status", acc_id, text, pid)

    def log(self, text, name=None, level=None):
        self.app.post("log", text, name, level)

    def wait(self, secs):
        return self.stop_evt.wait(secs)

    def settings(self):
        return self.app.get_settings()

    def command(self, cmd, acc_id):
        self.cmds.put((cmd, acc_id))
        self.wake.set()

    def notify_loss(self, acc, st, pid, kind, detail=None):
        """The fast log watcher and regular checks can see the same loss."""
        with self.notice_lock:
            if (self.stop_evt.is_set() or not pid or st["pid"] != pid
                    or st.get("notified") == pid):
                return
            st["notified"] = pid
            self.app.post("alert", kind, acc["name"], detail)

    def observe(self, acc, windows, closed_pid=None):
        """Only signal the launch thread. Never launch or terminate from the watcher."""
        key = acc["id"]
        st = self.state.get(key)
        if not st or not acc["enabled"] or self.stop_evt.is_set():
            return
        pid = st.get("watching")
        if not pid or pid != st["pid"] or pid in KILLED_PIDS:
            return
        info = windows.get(pid)
        if info is None:
            if is_alive(pid):
                return  # still loading, or a temporarily hidden window
            if closed_pid == pid:
                self.notify_loss(acc, st, pid, "crash")
        elif info["uid"] != st["uid"] or not info["uid"]:
            return
        elif info["dc"] > info["join"] and info["dc"] >= st["log_pos"]:
            self.notify_loss(acc, st, pid, "disconnect", disconnect_detail(info["reason"]))
        elif not (st["down"] and info["join"] >= st["log_pos"]
                  and info["join"] > max(info["dc"], info["home"])):
            return
        # Launch cooldowns still apply, but do not delay the notification.
        recovered = info and info["join"] > max(info["dc"], info["home"])
        if recovered or time.time() >= st["next_try"]:
            with self.notice_lock:
                if key not in self.pending:
                    self.pending.add(key)
                    self.wake.set()

    def wait_for_changes(self, seconds):
        """Respond to priority events between full scans without speeding up hung checks."""
        deadline = time.monotonic() + seconds
        while not self.stop_evt.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not self.wake.wait(remaining):
                return
            self.wake.clear()
            if self.stop_evt.is_set():
                return
            self.handle_cmds()
            with self.notice_lock:
                pending, self.pending = self.pending, set()
            for acc in self.app.snapshot_accounts():
                if self.stop_evt.is_set():
                    return
                key = acc["id"]
                if acc["enabled"] and (key in pending or self.state.get(key, {}).get("force")):
                    self.check(acc, urgent=True)

    # -- main loop
    def run(self):
        try:
            custom_player(self.settings())
        except Exception as exc:  # say so now; each launch checks again
            self.app.post("player_error", f"{exc}\n\nAuto-rejoin stays on and keeps trying.")
        self.run_accounts()

    def run_accounts(self):
        self.log("Auto-rejoin started.", level="info")
        next_heartbeat = time.time() + HEARTBEAT_SEC
        try:
            self.adopt_existing()
        except Exception as e:
            self.log(f"Couldn't check already-open windows: {e}")
        while not self.stop_evt.is_set():
            try:
                self.check_all()
                if time.time() >= next_heartbeat and not self.stop_evt.is_set():
                    next_heartbeat = time.time() + HEARTBEAT_SEC
                    self.heartbeat()
                self.wait_for_changes(self.settings()["check_interval_sec"])
            except Exception as exc:
                self.log(f"Something went wrong ({type(exc).__name__}: {exc}). Auto-rejoin stays on. "
                         f"Retrying in {CHECK_RETRY_SEC}s.", level="error")
                self.wait(CHECK_RETRY_SEC)
        self.log("Auto-rejoin stopped. Open Roblox windows were left running.", level="info")

    def check_all(self):
        self.handle_cmds()
        for acc in self.app.snapshot_accounts():
            if self.stop_evt.is_set():
                return
            self.handle_cmds()
            if acc["enabled"]:
                self.check(acc)
        if not self.stop_evt.is_set():
            try:
                self.close_dead_windows()
            except Exception as e:
                self.log(f"Couldn't check for disconnected windows: {e}")

    def heartbeat(self):
        """Periodic 'still alive' line so you can tell the PC hasn't slept or shut down."""
        enabled = [a for a in self.app.snapshot_accounts() if a["enabled"]]
        in_game = sum(1 for a in enabled
                      if self.st(a["id"])["pid"] and self.st(a["id"])["in_game"])
        self.log(level="plain", text=f"{HEARTBEAT_TEXT} and functioning "
                 f"({in_game}/{len(enabled)} account(s) in game).")

    def adopt_existing(self):
        """On Start: take over Roblox windows that are already open, so accounts
        already in a game aren't rejoined. Windows sitting in the app get closed."""
        pids = roblox_pids()
        if not pids:
            return
        self.log(f"Found {len(pids)} Roblox window(s) already open - checking which accounts are in game...",
                 level="info")
        # A window that's still loading hasn't written its user ID yet: give those up to
        # 60s, otherwise we'd launch a second window for the same account and they'd
        # kick each other forever.
        deadline = time.time() + 60
        while True:
            pids = roblox_pids()
            unknown = [p for p in pids if window_userid(p) is None]
            if not unknown or time.time() > deadline or self.stop_evt.is_set():
                break
            self.wait(3)
        if unknown:
            self.log(f"{len(unknown)} window(s) never showed which account they are - leaving them alone.",
                     level="warning")

        # which account is each window logged in as?
        managed = self.managed_uids()
        patterns = self.app.patterns()
        windows = {}  # user id -> (pid, what its log says)
        for pid in pids:
            path = find_log_for_pid(pid)
            if not path:
                continue
            info = new_log_info(path)
            try:
                PresenceWatcher.update_log(info, patterns)
            except OSError:
                continue
            uid = info["uid"]
            if uid:
                if uid in windows and uid in managed:  # two windows on one of our accounts:
                    kill(windows[uid][0])                # keep one, close the other
                windows[uid] = (pid, info)

        for acc in self.app.snapshot_accounts():
            if not acc["enabled"] or self.stop_evt.is_set():
                continue
            st = self.st(acc["id"])
            uid = self.account_uid(acc, st)
            if not uid or uid not in windows:
                continue
            pid, info = windows.pop(uid)
            join, dc, home = info["join"], info["dc"], info["home"]
            if join >= 0 and join > max(dc, home):
                st.update(pid=pid, watching=pid, log_path=info["path"], log_pos=info["pos"],
                          in_game=True, hung=0, launched_at=time.time(), next_try=0)
                self.status(acc["id"], "Running (was already in game)", pid=pid)
                self.log(f"Already in game (PID {pid}) - leaving it alone.", acc["name"], "success")
            elif dc > max(join, home):
                st["down"], st["down_at"] = True, time.time()
                self.app.post("stat", "down", acc["id"], pid)
                kill(pid)
                self.log(f"Disconnected before Start (PID {pid}) - closing it to rejoin.", acc["name"], "error")
            else:
                kill(pid)
                self.log(f"Open but not in a game (PID {pid}) - closing it to rejoin.", acc["name"], "warning")
        self.wait(2)

    def handle_cmds(self):
        while True:
            try:
                cmd, acc_id = self.cmds.get_nowait()
            except queue.Empty:
                return
            st = self.st(acc_id)
            if cmd == "rejoin":
                st["force"] = True
                st["next_try"] = 0
            elif cmd == "close":
                kill(st["pid"])
                st.update(pid=None, log_path=None, log_pos=0)
                self.status(acc_id, "Closed (disabled)", pid=None)

    def check(self, acc, urgent=False):
        """One account's check. Whatever goes wrong, this account is tried again later and the
        others carry on."""
        st = self.st(acc["id"])
        waiting = time.time() < st["next_try"] and not st["force"]
        try:
            self.check_recent_launch()
            if time.time() < self.hold_until and not st["force"]:
                return
            self.check_account(acc, urgent)
            if not waiting:  # it ran for real, so a new failure is worth a new alert
                st["errored"] = st["update_risk"] = False
        except InstallerConflict as exc:
            self.retry_later(acc, st, str(exc).rstrip("."))
        except PlayerError as exc:
            if isinstance(exc, CheckFailed) or not isinstance(exc, UnsafeRejoin):
                self.check_again(acc, st, str(exc))
                return
            # launching now could close the other games: keep checking until it's safe
            st["next_try"] = time.time() + CHECK_RETRY_SEC
            self.status(acc["id"], "Waiting - Roblox update risk")
            if not st.get("update_risk"):  # say it once, not once a minute
                st["update_risk"] = True
                self.app.post("client_change", acc["name"], f"{exc} Checking again every {CHECK_RETRY_SEC}s.")
        except CookieExpired:
            self.retry_later(acc, st, "Cookie expired")
        except Exception as exc:
            self.check_again(acc, st, f"Couldn't check this account ({type(exc).__name__}: {exc}).")

    def check_again(self, acc, st, why):
        st["next_try"] = time.time() + CHECK_RETRY_SEC
        self.status(acc["id"], f"Check failed - retrying in {CHECK_RETRY_SEC}s")
        self.log(f"{why} Retrying in {CHECK_RETRY_SEC}s.", acc["name"], "error")
        if not st.get("errored"):  # one alert, not one a minute
            st["errored"] = True
            # error details can hold file paths: they stay in the log on this PC
            self.app.post("alert", "failed", acc["name"], "Check Failed")

    def check_account(self, acc, urgent=False):
        st = self.st(acc["id"])
        if st["force"]:
            st["force"] = False
            self.restart(acc, st, "Rejoin requested")
            return

        cooling = time.time() < st["next_try"]
        if cooling and not (urgent and st["down"] and st.get("watching") == st["pid"] and st["pid"]):
            return

        if not is_alive(st["pid"]):
            if cooling:
                return
            # Roblox often hands a launch to another process (its tray process), and the
            # one we picked was only the hand-off stub. If the account's game is running
            # in another window, follow that one instead of killing it as a "duplicate".
            moved = self.find_account_window(acc, st) if st["pid"] else None
            if moved:
                st.update(pid=moved, log_path=find_log_for_pid(moved), hung=0)
                st["log_pos"] = self.launch_log_start(st)
                st["watching"] = moved
                self.status(acc["id"], "Running", pid=moved)
                return
            self.launch(acc, st, "Window closed or crashed" if st["pid"] else None)
            return

        if not st["log_path"]:
            st["log_path"] = find_log_for_pid(st["pid"])
        old_pos = st["log_pos"]
        text = self.read_new_log(st)

        join, dc, home, dc_text = log_marks(text, self.app.patterns())
        if cooling and join <= max(dc, home):
            # Only a confirmed recovery may be consumed during the launch cooldown.
            st["log_pos"] = old_pos
            return
        if dc > join:
            self.notify_loss(acc, st, st["pid"], "disconnect", disconnect_detail(dc_text))
            self.restart(acc, st, f"Disconnected ({dc_text})")
            return

        # Kicked back to the Roblox app home page (or never left it)?
        stages = STAGE_RE.findall(text)
        if stages:
            st["in_game"] = stages[-1] == "UGCGame"
            if stages[-1] in APP_HOME_STAGES:
                self.restart(acc, st, "Sitting in the Roblox app, not in game")
                return
        elif IN_GAME_RE.search(text):
            st["in_game"] = True
        if st["in_game"] and st["down"]:  # back in game: that disconnect is over
            st["down"] = st["awaiting"] = False
            took = time.time() - st.get("down_at", time.time())
            self.log(f"Recovered - back in game {fmt_dur(took, seconds=True)} after it dropped.",
                     acc["name"], "success")
            self.app.post("alert", "rejoin_success", acc["name"])
        if (st["log_path"] and not st["in_game"]
                and time.time() - st["launched_at"] > self.settings()["join_timeout_sec"]):
            self.restart(acc, st, "Never got into the game")
            return

        if join > max(dc, home) or IN_GAME_RE.search(text):
            st["recheck"] = None  # it got back in by itself
        elif st.get("recheck"):
            self.restart(acc, st, st["recheck"])
            return

        if urgent:
            return

        if window_hung(st["pid"]):
            st["hung"] += 1
            if st["hung"] == 1:
                self.log("Stopped responding - watching it.", acc["name"], "warning")
            if st["hung"] >= HUNG_CHECKS_BEFORE_REJOIN:
                self.restart(acc, st, "Window frozen (Not Responding)")
                return
            self.status(acc["id"], "Window not responding - watching")
        elif st["hung"]:
            st["hung"] = 0
            self.status(acc["id"], "Running")

    def restart(self, acc, st, reason):
        """Close this account's Roblox window and join again."""
        custom_player(self.settings())
        if is_alive(st["pid"]):
            # The log lines behind this are already read, so if the rejoin can't go ahead yet
            # remember it. A frozen window is seen again by itself, and may have recovered.
            st["recheck"] = None if reason.startswith("Window frozen") else reason
            protect_other_games(self.launch_uid(acc, st), self.settings(), roblox_pids(), [st["pid"]])
            kill(st["pid"])
            if self.wait(2):
                return
        self.launch(acc, st, reason)

    def read_new_log(self, st):
        if not st["log_path"]:
            return ""
        try:
            with open(st["log_path"], "rb") as f:
                f.seek(st["log_pos"])
                raw = f.read()
        except OSError:
            return ""
        st["log_pos"] += len(raw)
        return SPAM_RE.sub(b"", raw).decode("utf-8", "ignore")

    def retry_later(self, acc, st, why):
        if st["down"]:
            self.app.post("stat", "fail", acc["id"], None)
            st["awaiting"] = False
        st["fails"] += 1
        delay = min(60 * st["fails"], 600)
        st["next_try"] = time.time() + delay
        self.status(acc["id"], f"{why} - retrying in {delay}s", pid=None)
        self.log(f"{why}.", acc["name"], "error")
        self.app.post("alert", "failed", acc["name"])
        self.log(f"Retrying in {fmt_dur(delay, seconds=True)}.", acc["name"], "retry")

    def launch(self, acc, st, reason=None):
        s = self.settings()
        custom_player(s)
        if reason and reason != "Rejoin requested":
            if st["awaiting"]:  # the last rejoin didn't get it back in game
                self.app.post("stat", "fail", acc["id"], None)
                st["awaiting"] = False
            elif not st["down"]:
                st["down"], st["down_at"] = True, time.time()
                self.app.post("stat", "down", acc["id"], st["pid"])
        if reason:
            kind = ("crash" if reason.startswith("Window closed") else "frozen" if reason.startswith("Window frozen")
                    else "disconnect" if reason.startswith("Disconnected") else None)
            if kind:
                detail = disconnect_detail(reason) if kind == "disconnect" else None
                self.notify_loss(acc, st, st["pid"], kind, detail)
            level = ("info" if reason == "Rejoin requested" else
                     "warning" if reason.startswith(("Sitting", "Never")) else "error")
            self.log(f"{reason}.", acc["name"], level)
            self.log("Rejoining...", acc["name"], "retry")
        st.update(pid=None, watching=None, notified=None, recheck=None, log_path=None, log_pos=0, hung=0, in_game=False,
                  launched_at=time.time())

        if not acc.get("place_id"):
            st["next_try"] = time.time() + 30
            self.status(acc["id"], "No game set", pid=None)
            return

        # No internet: don't burn retries, just try again on the next check.
        if not internet_ok():
            if not st["offline"]:
                self.log("No internet - will rejoin once it's back.", acc["name"], "warning")
            st["offline"] = True
            self.status(acc["id"], "Waiting for internet...", pid=None)
            return
        if st["offline"]:
            self.log("Internet is back.", acc["name"], "success")
            st["offline"] = False

        protect_other_games(self.launch_uid(acc, st), s, roblox_pids())
        self.status(acc["id"], "Launching...", pid=None)
        self.log("Launching...", acc["name"], "info")
        started = time.time()
        self.close_duplicates(acc, st)
        try:
            player, _ = self.dispatch_game(acc, st, s)
        except PlayerError:
            raise
        except Exception as e:
            self.retry_later(acc, st, "Cookie expired" if "expired" in str(e) else f"Launch failed: {e}")
            return
        if self.stop_evt.is_set():
            return

        if not st["pid"]:
            if st.get("update_failed") and not self.stop_evt.is_set():
                self.retry_later(acc, st, "Roblox installer conflict" if st["update_failed"] == "busy"
                                 else "Roblox installation failed")
                return
            if not self.stop_evt.is_set():
                # only now say the launch record may be to blame: before a launch it's just
                # a guess, and Roblox often launches fine anyway
                try:
                    stale = stale_tray_record()
                except Exception:
                    stale = False
                if stale:
                    self.log("Roblox's launch record looks broken (its tray process was closed while "
                             "games were open). If launches keep failing, close EVERY Roblox window "
                             "once to reset it.", acc["name"], "warning")
                self.retry_later(acc, st, "Client never opened")
            return
        if st["uid"]:
            position_when_ready(st["uid"], acc)
        deadline = time.time() + 30
        while time.time() < deadline and not st["log_path"] and not self.stop_evt.is_set():
            st["log_path"] = find_log_for_pid(st["pid"])
            if not st["log_path"]:
                self.wait(1)
        st["log_pos"] = self.launch_log_start(st)

        st["fails"] = 0
        if st["down"]:
            st["awaiting"] = True
        st["next_try"] = time.time() + s["min_seconds_between_rejoins"]
        st["watching"] = st["pid"]
        game = self.app.cfg["game_names"].get(str(acc["place_id"])) or f"place {acc['place_id']}"
        where = f"{game} (private server)" if acc.get("link_code") else game
        self.status(acc["id"], "Running" if st["log_path"] else "Running (crash detection only)", pid=st["pid"])
        self.log(f"Joined {where} · PID {st['pid']}", acc["name"], "success")
        # the gap runs from this launch's start, so it's the real time between launches
        self.wait(max(0, s["seconds_between_launches"] - (time.time() - started)))


# ===================================================================== presence
class PresenceWatcher(threading.Thread):
    """Always running (rejoiner on or off): works out which accounts are in a game.

    1. Roblox windows on this PC: reads each window's log to see which account it is
       and whether it's in a game right now (no network needed, updates fast).
    2. Roblox's presence API, for accounts with no window here (e.g. playing on
       another PC or a phone).
    Posts ("presence", account id, state) with state in game / online / offline.
    """

    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.stop_evt = threading.Event()
        self.wake = threading.Event()
        self.uids = {}      # cookie -> user id
        self.names = {}     # cookie -> Roblox username
        self.uid_retry = {}  # cookie -> time to try again after a failed lookup
        self.windows = {}   # pid -> {"path", "pos", "uid", "join", "dc", "home"}
        self.last = {}      # account id -> state last posted
        self.uid_pid = {}   # user id -> this PC's window for that account (in game preferred)
        self.client_versions = {}
        self.last_pid = {}  # account id -> window pid last posted
        self.closed = {}  # account -> (monotonic close time, pid), masks stale API responses
        self.remote = {}
        self.sessions = {}  # cookie -> its Roblox session, reused by the network thread
        self.network_wake = threading.Event()
        self.known = None
        self.retry_log = {}
        KILL_WAKE.append(self.wake)

    def run(self):
        threading.Thread(target=self.network_loop, daemon=True).start()
        while not self.stop_evt.is_set():
            self.wake.clear()
            try:
                self.scan()
            except Exception:
                pass  # keep watching after a transient Windows error
            self.wake.wait(LOCAL_SCAN_SEC)

    def network_loop(self):
        """Never block local window tracking on identity, presence or tray cleanup."""
        while not self.stop_evt.is_set():
            self.network_wake.clear()
            accounts = self.app.snapshot_accounts()
            for cookie in self.sessions.keys() - {a["cookie"] for a in accounts}:
                self.sessions.pop(cookie).close()  # removed, or logged in again
            for acc in accounts:
                if self.stop_evt.is_set():
                    return
                cookie = acc["cookie"]
                uid = self.uid_for(cookie)
                real = self.names.get(cookie)
                if real and real != acc["name"]:
                    self.app.post("rename", acc["id"], real)
            self.wake.set()
            for acc in accounts:
                if self.stop_evt.is_set():
                    return
                uid = self.uids.get(acc["cookie"])
                if uid is None or uid in self.uid_pid:
                    continue
                started = time.monotonic()
                try:
                    kind = self.presence_of(acc["cookie"], uid)
                except Exception:
                    continue
                state = {1: "online", 2: "game", 3: "online"}.get(kind, "offline")
                self.remote[uid] = (started, state)
                self.wake.set()
            try:
                n = clear_roblox_tray()
                if n:
                    self.app.post("log", f"Cleared {n} leftover Roblox tray process(es).", None)
            except Exception:
                pass
            self.network_wake.wait(PRESENCE_EVERY_SEC)

    def presence_of(self, cookie, uid):
        """Keeps the connection and CSRF token, so it's one request instead of two."""
        session = self.sessions.get(cookie)
        if session is None:
            session = self.sessions[cookie] = session_for(cookie)
        try:
            return get_presence(session, uid)
        except Exception:
            self.sessions.pop(cookie).close()  # start clean next time
            raise

    def uid_for(self, cookie):
        if cookie in self.uids:
            return self.uids[cookie]
        if time.time() < self.uid_retry.get(cookie, 0):
            return None
        try:
            u = get_user(cookie)
            self.uids[cookie] = int(u["id"])
            self.names[cookie] = u["name"]
            return self.uids[cookie]
        except Exception:
            self.uid_retry[cookie] = time.time() + 300  # expired cookie / offline
            return None

    def local_windows(self):
        """user id -> True if that account's window on this PC is in a game."""
        now = time.time()
        for pid, t in list(KILLED_PIDS.items()):
            if now - t > 60:
                KILLED_PIDS.pop(pid, None)
        # A closed window can leave a running tray process. Track actual game windows.
        pids = {pid for _, pid in game_windows() if pid not in KILLED_PIDS}
        for pid in self.windows.keys() - pids:
            del self.windows[pid]
        for pid in self.retry_log.keys() - pids:
            del self.retry_log[pid]
        patterns = self.app.patterns()
        result = {}
        uid_pid = {}
        for pid in pids:
            info = self.windows.get(pid)
            if info is None:
                if now < self.retry_log.get(pid, 0):
                    continue
                path = find_log_for_pid(pid) if is_alive(pid) else None
                if not path:
                    self.retry_log[pid] = now + 0.5
                    continue
                self.retry_log.pop(pid, None)
                info = self.windows[pid] = new_log_info(path)
            try:
                self.update_log(info, patterns)
            except OSError:
                pass  # retain the last known state if the file is temporarily locked
            uid = info["uid"]
            if uid is not None:
                in_game = info["join"] > max(info["dc"], info["home"])
                if in_game or uid not in uid_pid:
                    uid_pid[uid] = pid
                result[uid] = result.get(uid, False) or in_game
        self.uid_pid = uid_pid
        return result

    @staticmethod
    def update_log(info, patterns):
        path = info["path"]
        size = path.stat().st_size
        if size == info["pos"]:
            return
        if size < info["pos"]:
            info.update(pos=0, uid=None, uid_start=-1, join=-1, dc=-1, home=-1, reason="", tail=b"", channel=None)
        with path.open("rb") as f:
            f.seek(info["pos"])
            while chunk := f.read(LOG_CHUNK):
                PresenceWatcher.read_log_chunk(info, chunk, patterns)

    @staticmethod
    def read_log_chunk(info, chunk, patterns):
        # Keep a short overlap for messages split between two writes.
        tail = info.get("tail", b"")
        base = info["pos"] - len(tail)
        raw = tail + chunk
        info["pos"] += len(chunk)
        info["tail"] = raw[-LOG_OVERLAP:]
        slim = SPAM_RE.sub(b"", raw)
        if len(slim) < len(raw) // 2:  # mostly spam: only look closer if the rest says something
            rest = slim.decode("latin1")
            if (max(log_marks(rest, patterns)[:3]) < 0 and not USERID_RE.search(rest)
                    and not CHANNEL.search(rest)):
                return
        # Log markers are ASCII. One character per byte keeps offsets comparable
        # with the engine's binary log cursor even after non-ASCII chat messages.
        text = raw.decode("latin1")
        if "RobloxChannel has been set to" in text or "The channel is " in text:
            for line in text.splitlines(keepends=True):
                match = CHANNEL.search(line) if line.endswith("\n") else None
                if match:
                    info["channel"] = match[1].lower()
        # Roblox can log the join before the first user ID, even in a prior write.
        # Only discard earlier events when the tray actually switches accounts.
        start = 0
        for match in USERID_RE.finditer(text):
            uid = int(match.group(1))
            offset = base + match.start()
            if not uid or offset < info.get("uid_start", -1):
                continue
            if info["uid"] is not None and uid != info["uid"] and offset != info.get("uid_start"):
                info.update(join=-1, dc=-1, home=-1, reason="")
                start = match.start()
            info.update(uid=uid, uid_start=offset)
        base += start
        text = text[start:]
        join, dc, home, reason = log_marks(text, patterns)
        if join >= 0:
            info["join"] = max(info["join"], base + join)
        if home >= 0:
            info["home"] = max(info["home"], base + home)
        if dc >= 0 and base + dc >= info["dc"]:
            info.update(dc=base + dc, reason=reason)

    def scan(self):
        accounts = self.app.snapshot_accounts()
        cookies = {a["cookie"] for a in accounts}
        if self.known is not None and cookies - self.known:
            self.network_wake.set()
        self.known = cookies
        local = self.local_windows()
        now = time.monotonic()
        engine = self.app.engine
        for acc in accounts:
            key = acc["id"]
            uid = self.uids.get(acc["cookie"])
            closed_pid = None
            if uid in local:
                self.closed.pop(key, None)
                state = "game" if local[uid] else "online"
                info = self.windows[self.uid_pid[uid]]
                channel = info.get("channel")
                version = info["path"].name.split("_", 1)[0]
                if channel and local[uid] and re.fullmatch(r"\d{1,10}(?:\.\d{1,10}){3}", version):
                    current = (channel, version)
                    previous = self.client_versions.get(uid)
                    if previous != current:
                        self.client_versions[uid] = current
                        if previous:
                            self.app.post("client_change", acc["name"],
                                          f"Roblox switched from {previous[0]} ({previous[1]}) to {channel} ({version}).")
                        elif channel not in ("live", "production"):
                            self.app.post("client_change", acc["name"],
                                          f"Playing on the non-production channel {channel} ({version}).")
            else:
                if self.last_pid.get(key) is not None:
                    self.closed[key] = (now, self.last_pid[key])
                sampled, state = self.remote.get(uid, (0, "offline"))
                if key in self.closed:
                    closed, closed_pid = self.closed[key]
                    if sampled < closed or (state != "offline" and now - closed < KILL_GRACE_SEC):
                        state = "offline"
                    else:
                        self.closed.pop(key, None)
            self.publish(acc, uid, state)
            if engine:
                engine.observe(acc, self.windows, closed_pid)

    def publish(self, acc, uid, state):
        if self.last.get(acc["id"]) != state:
            self.last[acc["id"]] = state
            self.app.post("presence", acc["id"], state)
        pid = self.uid_pid.get(uid) if uid is not None else None
        if self.last_pid.get(acc["id"]) != pid:
            self.last_pid[acc["id"]] = pid
            self.app.post("window", acc["id"], pid)


def game_windows():
    """[(hwnd, pid)] of every Roblox game window."""
    out = []
    u32 = ctypes.windll.user32
    enum = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _):
        cls = ctypes.create_unicode_buffer(64)
        u32.GetClassNameW(ctypes.c_void_p(hwnd), cls, 64)
        if cls.value == GAME_WINDOW_CLASS and u32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            owner = ctypes.c_ulong()
            u32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(owner))
            out.append((hwnd, owner.value))
        return True

    u32.EnumWindows(enum(cb), None)
    return out


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _WindowPlacement(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint), ("flags", ctypes.c_uint),
                ("showCmd", ctypes.c_uint), ("minimum", ctypes.c_long * 2),
                ("maximum", ctypes.c_long * 2), ("normal", _RECT)]


def capture_position(hwnd, rank):
    # WINDOWPLACEMENT retains the restored bounds even while minimized.
    p = _WindowPlacement(length=ctypes.sizeof(_WindowPlacement))
    if ctypes.windll.user32.GetWindowPlacement(ctypes.c_void_p(hwnd), ctypes.byref(p)):
        r = p.normal
        return [rank, r.left, r.top, r.right, r.bottom, int(p.showCmd == 3 or bool(p.flags & 2))]


def deploy_position(hwnd, position):
    _, left, top, right, bottom, maximized = position
    u32 = ctypes.windll.user32
    h = ctypes.c_void_p(hwnd)
    p = _WindowPlacement(length=ctypes.sizeof(_WindowPlacement),
                         showCmd=3 if maximized else 4,  # maximize or show without activation
                         normal=_RECT(left, top, right, bottom))
    p.minimum[:] = p.maximum[:] = (-1, -1)
    if not u32.SetWindowPlacement(h, ctypes.byref(p)):
        return False
    # Raise back-to-front without resizing, moving or activating.
    return bool(u32.SetWindowPos(h, None, 0, 0, 0, 0, 0x0013))


def make_fullscreen(hwnd):
    """Fill the screen as a normal window: maximized, keeping the title bar and border,
    with the taskbar still showing (not exclusive/borderless full screen)."""
    u32 = ctypes.windll.user32
    h = ctypes.c_void_p(hwnd)
    if not u32.IsZoomed(h):
        u32.ShowWindow(h, 3)  # SW_MAXIMIZE


def saved_position(account):
    pos = account.get("position")
    if (isinstance(pos, list) and len(pos) == 6
            and all(type(n) is int and -2**31 <= n < 2**31 for n in pos)
            and pos[3] > pos[1] and pos[4] > pos[2]):
        return pos


def position_when_ready(uid, acc, timeout=180):
    """Wait until Roblox finishes sizing this account's game window."""
    maximized = acc.get("fullscreen", False)
    pos = saved_position(acc)
    if not maximized and not pos:
        return

    def apply_position(hwnd):
        if maximized:
            make_fullscreen(hwnd)
        else:
            deploy_position(hwnd, pos)

    def run():
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(2)
            for hwnd, pid in game_windows():
                path = find_log_for_pid(pid)
                if not path:
                    continue
                if log_userid(path) != uid:
                    continue
                try:
                    text = path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                stages = STAGE_RE.findall(text)
                if stages and stages[-1] == "UGCGame":
                    apply_position(hwnd)
                    time.sleep(3)  # once more, in case Roblox resized it while loading
                    if ctypes.windll.user32.IsWindow(ctypes.c_void_p(hwnd)):
                        apply_position(hwnd)
                    return

    threading.Thread(target=run, daemon=True).start()


def quick_launch(acc, settings, stop=None, app=None, worker=None):
    """Launch this account into its game, nothing else (used by Launch Selected when
    auto-rejoin is off). First closes any Roblox window already logged into it: two
    windows on one account keep kicking each other. Returns the version note for the log."""
    if not acc.get("place_id"):
        raise RuntimeError("no game set (Edit the account to add one)")
    custom_player(settings)  # verify before closing any running game
    uid = int(get_user(acc["cookie"])["id"])
    worker = worker or Engine(app)
    worker.check_recent_launch()
    if stop is not None:
        worker.stop_evt = stop
    st = worker.st(acc["id"])
    st["uid"] = uid
    pids = roblox_pids()
    old = [pid for pid in pids if window_userid(pid) == uid]
    if not worker.launch_anyway:
        protect_other_games(uid, settings, pids, old)
    if worker.stop_evt.is_set():
        return
    for pid in old:
        kill(pid)
    if old and worker.wait(2):
        return
    _, note = worker.dispatch_game(acc, st, settings)
    if worker.stop_evt.is_set():
        return
    if not st["pid"]:
        if st.get("update_failed") == "busy":
            raise RuntimeError("Roblox installer conflict persisted after retry")
        raise RuntimeError("Roblox installation failed" if st.get("update_failed") else "Client never opened")
    position_when_ready(uid, acc)
    return note


# ==================================================================== dialogs
class GameFrame(ttk.Frame):
    """The Game section of the account window, laid out like Settings: a titled row with
    the Public / Private choice on the right, then the boxes."""

    def __init__(self, master, place_id=None, link_code=""):
        super().__init__(master)
        self.columnconfigure(0, weight=1)
        self.mode = tk.StringVar(value="private" if link_code else "public")
        ttk.Label(self, text="Game").grid(row=0, column=0, sticky="w")
        pick = ttk.Frame(self)
        pick.grid(row=0, column=1, sticky="e", padx=(px(16), 0))
        ttk.Radiobutton(pick, text="Public Server", variable=self.mode, value="public",
                        command=self._sync).pack(side="left")
        ttk.Radiobutton(pick, text="Private Server", variable=self.mode, value="private",
                        command=self._sync).pack(side="left", padx=(px(12), 0))

        # only one box shows: the game for Public Server, the server link for Private Server
        self.place_lbl = ttk.Label(self, text="Place ID or Game Link", foreground=FG_DIM)
        self.place_lbl.grid(row=2, column=0, columnspan=2, sticky="w", pady=(px(10), px(2)))
        self.place = ttk.Entry(self, width=64)
        self.place.grid(row=3, column=0, columnspan=2, sticky="ew", ipady=px(2))
        if place_id:
            self.place.insert(0, str(place_id))

        self.priv_lbl = ttk.Label(self, text="Private Server Link", foreground=FG_DIM)
        self.priv_lbl.grid(row=4, column=0, columnspan=2, sticky="w", pady=(px(10), px(2)))
        self.priv = ttk.Entry(self, width=64)
        self.priv.grid(row=5, column=0, columnspan=2, sticky="ew", ipady=px(2))
        if link_code:
            self.priv.insert(0, link_code)
        self._sync()

    def _sync(self):
        private = self.mode.get() == "private"
        for w in (self.place_lbl, self.place):
            w.grid_remove() if private else w.grid()
        for w in (self.priv_lbl, self.priv):
            w.grid() if private else w.grid_remove()

    def resolve(self, cookie=None):
        """Returns (place_id, link_code). Raises ValueError with a friendly message."""
        place = parse_place(self.place.get()) if self.place.get().strip() else None
        if self.mode.get() == "public":
            if not place:
                raise ValueError("Enter a place ID (the number in roblox.com/games/<number>/...).")
            return place, ""

        priv = self.priv.get().strip()
        if not priv:
            raise ValueError("Paste the private server link.")
        link_place, code, share = parse_private(priv)
        if share:
            if not cookie:
                raise ValueError("Add a cookie first - it's needed to read share links.")
            link_place, code = resolve_share_link(cookie, share)
        place = link_place or place
        if not place:
            raise ValueError("Couldn't tell which game that server is for. Paste the whole private "
                             "server link, not just its code.")
        if not code:
            raise ValueError("Couldn't find the private server code in that link.")
        return place, code


class AccountDialog(tk.Toplevel):
    def __init__(self, master, acc=None, title=None):
        super().__init__(master)
        acc = acc or {}
        self.title(title or ("Edit account" if acc else "Add account"))
        self.resizable(False, False)
        self.transient(master)
        dark_titlebar(self)
        self.result = None

        body = ttk.Frame(self, padding=px(16))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)

        # the name is always the account's Roblox username (read from the cookie)
        self.old_name = acc.get("name", "")
        ttk.Label(body, text="Username").grid(row=0, column=0, sticky="w")
        self.name = ttk.Label(body, text=self.old_name or "(filled in from the cookie)",
                              foreground=FG if self.old_name else FG_DIM)
        self.name.grid(row=0, column=1, sticky="e", padx=(px(16), 0))

        ttk.Label(body, text="Cookie").grid(row=2, column=0, sticky="w", pady=(px(14), 0))
        tools = ttk.Frame(body)
        tools.grid(row=2, column=1, sticky="e", padx=(px(16), 0), pady=(px(14), 0))
        self.show = tk.BooleanVar()
        ttk.Checkbutton(tools, text="Show", variable=self.show,
                        command=lambda: self.cookie.configure(show="" if self.show.get() else "•")).pack(side="left")
        ttk.Button(tools, text="Check Cookie", command=self.check).pack(side="left", padx=(px(8), 0))
        self.cookie = ttk.Entry(body, width=60, show="•")
        self.cookie.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(px(6), 0), ipady=px(2))
        self.cookie.insert(0, acc.get("cookie", ""))

        self.enabled = acc.get("enabled", True)  # turned on/off from the main list, not here

        self.game = GameFrame(body, acc.get("place_id"), acc.get("link_code", ""))
        self.game.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(px(16), 0))

        modes = ttk.Frame(body)
        modes.grid(row=10, column=0, columnspan=2, sticky="ew", pady=(px(14), 0))
        ttk.Label(modes, text="Positioning").pack(side="left", padx=(0, px(10)))
        self.fullscreen = tk.BooleanVar(value=acc.get("fullscreen", False))
        ttk.Radiobutton(modes, text="Maximized", variable=self.fullscreen, value=True).pack(side="left")
        ttk.Radiobutton(modes, text="Saved", variable=self.fullscreen, value=False).pack(
            side="left", padx=(px(8), 0))
        fps = ttk.Frame(modes)
        fps.pack(side="right", padx=(px(18), 0))
        ttk.Label(fps, text="FPS Cap").pack(side="left", padx=(0, px(10)))
        # ‹ 10 FPS ›: the arrows step through FPS_CAPS (Off, 5, 10, ...)
        self.fps_cap = tk.StringVar()
        self.fps_i = FPS_CAPS.index(fps_cap_value(acc.get("fps_cap")))

        def step(d):
            self.fps_i = min(len(FPS_CAPS) - 1, max(0, self.fps_i + d))
            c = FPS_CAPS[self.fps_i]
            self.fps_cap.set(f"{c} FPS" if c else "Off")
            down.state(["disabled"] if self.fps_i == 0 else ["!disabled"])
            up.state(["disabled"] if self.fps_i == len(FPS_CAPS) - 1 else ["!disabled"])

        down = ttk.Button(fps, text="‹", width=2, command=lambda: step(-1))
        down.pack(side="left")
        ttk.Label(fps, textvariable=self.fps_cap, width=7, anchor="center").pack(side="left", padx=px(4))
        up = ttk.Button(fps, text="›", width=2, command=lambda: step(1))
        up.pack(side="left")
        step(0)

        btns = ttk.Frame(body)
        btns.grid(row=11, column=0, columnspan=2, sticky="e", pady=(px(18), px(0)))
        ttk.Button(btns, text="Apply", command=self.save).pack(side="left")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="left", padx=(px(8), 0))
        self.bind("<Escape>", lambda e: self.destroy())

        self.grab_set()
        self.cookie.focus_set()
        self.wait_window()

    def check(self):
        cookie = self.cookie.get().strip()
        if not cookie:
            messagebox.showerror("Cookie", "Paste a cookie first.", parent=self)
            return
        try:
            u = get_user(cookie)
        except Exception as e:
            messagebox.showerror("Cookie", f"Didn't work: {e}", parent=self)
            return
        self.name.configure(text=u["name"], foreground=FG)
        messagebox.showinfo("Cookie", f"Works - logged in as {u['name']}.", parent=self)

    def save(self):
        cookie = self.cookie.get().strip()
        if not cookie:
            messagebox.showerror("Missing cookie", "Paste the account's .ROBLOSECURITY cookie.", parent=self)
            return
        try:
            place, code = self.game.resolve(cookie)
        except Exception as e:
            messagebox.showerror("Game", str(e), parent=self)
            return
        try:
            name = get_user(cookie)["name"]
        except RuntimeError as e:  # cookie rejected by Roblox
            messagebox.showerror("Cookie", f"Didn't work: {e}", parent=self)
            return
        except Exception:  # no internet right now: keep the old name, fixed on next check
            name = self.old_name or "account"
        self.result = {"name": name, "cookie": cookie, "place_id": place,
                       "link_code": code, "enabled": self.enabled,
                       "fullscreen": self.fullscreen.get(),
                       "fps_cap": FPS_CAPS[self.fps_i]}
        self.destroy()


# ========================================================================= app
class OnboardingWizard(tk.Toplevel):
    """First-run setup: welcome, add accounts, a few options, then how to use it.
    Closing it at any step counts as done; it can be run again from Settings."""

    W, H = 560, 360

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title(f"Welcome to {APP_TITLE}")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(app)
        dark_titlebar(self)
        self.logo = None
        if _PILImage and APP_LOGO.exists():
            try:
                from PIL import ImageTk
                self.logo = ImageTk.PhotoImage(_PILImage.open(APP_LOGO).resize((px(84), px(84))))
            except Exception:
                self.logo = None
        body = tk.Frame(self, bg=BG, padx=px(28), pady=px(22))
        body.pack(fill="both", expand=True)
        self.content = tk.Frame(body, bg=BG, width=px(self.W), height=px(self.H))
        self.content.pack_propagate(False)
        self.content.pack()
        nav = tk.Frame(body, bg=BG)
        nav.pack(fill="x", pady=(px(14), 0))
        self.steps = tk.Label(nav, bg=BG, fg=FG_DIM, font=(FONT, 9))
        self.steps.pack(side="left")
        self.next_btn = ttk.Button(nav, text="Next", style="Accent.TButton", command=self.next)
        self.next_btn.pack(side="right")
        self.back_btn = ttk.Button(nav, text="Back", command=self.back)
        self.back_btn.pack(side="right", padx=(0, px(8)))
        self.pages = [self.page_welcome, self.page_accounts, self.page_options, self.page_done]
        self.page = 0
        self.protocol("WM_DELETE_WINDOW", self.finish)
        self.bind("<Escape>", lambda e: self.finish())
        self.show()
        self.update_idletasks()
        x = app.winfo_rootx() + (app.winfo_width() - self.winfo_reqwidth()) // 2
        y = app.winfo_rooty() + (app.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self.lift()
        self.focus_force()

    # ---- helpers
    def label(self, text, size=10, color=FG, bold=False, pady=(0, 0), wrap=True):
        lbl = tk.Label(self.content, text=text, bg=BG, fg=color, justify="left", anchor="w",
                       font=(FONT, size),
                       wraplength=px(self.W) if wrap else 0)
        lbl.pack(fill="x", pady=pady)
        return lbl

    def check(self, text, hint, is_on, flip):
        row = tk.Label(self.content, text="  " + text, font=(FONT, 10), bg=BG, fg=FG, compound="left",
                       cursor="hand2", anchor="w", image=self.app.box_on if is_on() else self.app.box_off)
        row.pack(fill="x", pady=(px(12), 0))
        self.label(hint, 9, FG_DIM).configure(padx=px(30))

        def clicked(_e=None):
            flip()
            row.configure(image=self.app.box_on if is_on() else self.app.box_off)
        row.bind("<Button-1>", clicked)

    def show(self):
        for w in self.content.winfo_children():
            w.destroy()
        self.pages[self.page]()
        last = self.page == len(self.pages) - 1
        self.steps.configure(text=f"Step {self.page + 1} of {len(self.pages)}")
        if self.page:
            self.back_btn.pack(side="right", padx=(0, px(8)))
        else:
            self.back_btn.pack_forget()
        if last:
            self.next_btn.configure(text="Finish")
        elif self.page == 1 and not self.app.snapshot_accounts():
            self.next_btn.configure(text="Skip For Now")
        else:
            self.next_btn.configure(text="Next" if self.page else "Get Started")

    def next(self):
        if self.page == len(self.pages) - 1:
            self.finish()
            return
        self.page += 1
        self.show()

    def back(self):
        self.page = max(0, self.page - 1)
        self.show()

    def finish(self):
        with self.app.lock:
            self.app.cfg["onboarded"] = True
        self.app.persist()
        self.destroy()

    # ---- pages
    def page_welcome(self):
        if self.logo:
            tk.Label(self.content, image=self.logo, bg=BG).pack(anchor="w", pady=(0, px(10)))
        self.label(f"Welcome to {APP_TITLE}", 18, bold=True)
        self.label("Keeps all your Roblox accounts in game, around the clock.", 11, FG_DIM, pady=(px(2), px(14)))
        for line in ("●  Runs many Roblox accounts at once, one window each",
                     "●  Rejoins by itself after disconnects, crashes, error codes and freezes",
                     "●  Watch and control it from your phone, from anywhere"):
            self.label(line, 10, pady=(0, px(4)))
        self.label("Not affiliated with Roblox. Running several accounts may break Roblox's Terms of Use - "
                   "use it at your own risk.", 8, FG_DIM, pady=(px(18), 0))

    def page_accounts(self):
        self.label("Add Your Accounts", 16, bold=True)
        self.label("Log in with a browser (easiest), or paste a .ROBLOSECURITY cookie. You'll pick each "
                   "account's game as you add it. You can add more later with Add.",
                   10, FG_DIM, pady=(px(4), px(14)))
        btns = tk.Frame(self.content, bg=BG)
        btns.pack(fill="x")
        ttk.Button(btns, text="Log In With Browser", style="Accent.TButton",
                   command=self.app.add_via_browser).pack(side="left")
        ttk.Button(btns, text="Add With Cookie", command=self.add_cookie).pack(side="left", padx=(px(8), 0))
        self.label("ADDED SO FAR", 9, FG, bold=True, pady=(px(18), px(4)))
        self.added = self.label("", 10)
        self.refresh_added()

    def add_cookie(self):
        self.app.add()
        self.lift()

    def refresh_added(self):
        if not self.winfo_exists() or self.page != 1 or not self.added.winfo_exists():
            return
        names = [self.app.shown_name(a["name"]) for a in self.app.snapshot_accounts()]
        self.added.configure(text="\n".join("✓  " + n for n in names[-8:]) + (
            f"\n…and {len(names) - 8} more" if len(names) > 8 else "") if names else "None yet.",
            fg=FG if names else FG_DIM)
        if names and self.next_btn.cget("text").startswith("Skip"):
            self.next_btn.configure(text="Next")
        self.after(700, self.refresh_added)

    def page_options(self):
        self.label("A Few Options", 16, bold=True)
        self.label("You can change these any time in Settings.", 10, FG_DIM, pady=(px(4), px(4)))
        self.check("Start With Windows", "Opens NeverIdle (minimized) when you log in to Windows.",
                   startup_enabled, lambda: self.app.set_startup(not startup_enabled()))
        self.check("Start Rejoining When NeverIdle Opens",
                   "Presses start for you, so it keeps going on its own after a restart.",
                   lambda: self.app.cfg["settings"].get("auto_start", False), self.app.flip_auto_start)
        self.check("Remote", "See and control NeverIdle from your phone, anywhere. Pair it in Settings.",
                   lambda: bool(self.app.cfg["web"].get("enabled")),
                   lambda: self.app.set_phone_view(not self.app.cfg["web"].get("enabled")))

    def page_done(self):
        self.label("You're All Set", 18, bold=True)
        self.label("Here's the short version:", 10, FG_DIM, pady=(px(4), px(14)))
        for line in ("Start keeps every enabled account in game, rejoining whenever one drops.",
                     "Kill closes the accounts you select (select all, then kill, closes every window).",
                     "The Information button shows uptime, rejoins and recovery times.",
                     "Settings has Remote pairing, timings, startup options and this wizard."):
            self.label(line, 10, pady=(0, px(8)))
        if not self.app.snapshot_accounts():
            self.label("No accounts yet - add them any time with Add.", 10, YELLOW, pady=(px(8), 0))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.withdraw()  # stay hidden until themed
        try:
            self.cfg = load_config()
        except Exception as e:
            messagebox.showerror("config.json", f"Couldn't read config.json:\n{e}")
            sys.exit(1)
        locked = self.cfg.pop("locked", None)
        if APP_ICON.exists():
            try:
                self.iconbitmap(default=str(APP_ICON))  # every window gets the app logo
                self.iconbitmap(str(APP_ICON))
            except tk.TclError:
                pass
        apply_theme(self)
        self.geometry(f"{px(1180)}x{px(720)}")
        self.minsize(px(800), px(460))
        self._normal_geom = None  # last size/position while not minimized or maximized
        self.restore_window_geometry()
        self.bind("<Configure>", self._track_geometry, add="+")

        self.lock = threading.Lock()
        self.events = queue.Queue()
        self.status_text = {}
        self.pids = {}
        self.engine = None
        self.presence = {}  # account id -> game / online / offline
        self.win_pid = {}   # account id -> its Roblox window on this PC (from the watcher)
        self.pid_started = {}  # pid -> when that window opened (for the runtime column)
        self.stat_store = StatsStore()
        self.session_started = None  # when Start was pressed
        self.in_game_since = {}      # account id -> start of its current in-game stretch
        self.down_since = {}         # account id -> (when it disconnected, its old window pid)
        self.stats_win = None
        self._stats_tick = time.time()
        self._stats_saved = time.time()
        self.dots = {state: self.make_dot(color) for state, color in self.PRESENCE_COLORS.items()}
        self.box_off, self.box_on = self.make_checkbox(False), self.make_checkbox(True)
        self.style_indicators()

        self.web = None
        self.activity = ActivityLog()
        self.last_problem = None  # (time, level, account, text) shown in the footer
        self.build_ui()
        self.refresh_tree()
        self.set_running(False)
        self.after(50, self.drain)
        self.after(15000, self.tick_runtimes)
        self.after(5000, self.tick_stats)
        self.fps_limiter = FpsLimiter()
        self.fps_ready = threading.Event()
        threading.Thread(target=self.recover_fps, daemon=True).start()
        self.after(2000, self.sync_fps_caps)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.in_tray = False
        self.tray_hint_shown = False
        self.tray = TrayIcon(lambda what: self.post("tray", what))
        self.tray.start()
        self.watcher = PresenceWatcher(self)
        self.client_notices = {}
        self.pending_client_changes = []

        # show the window only now, fully built and at its real size (no blank flash)
        self.update_idletasks()
        dark_titlebar(self)
        taskbar_identity(self)
        self.deiconify()
        if self.cfg["window"].get("zoomed"):
            self.state("zoomed")
        self.after(1, self.watcher.start)
        threading.Thread(target=self.watch_client_changes, daemon=True).start()
        self.after(100, self.start_web)
        self.after(200, lambda: threading.Thread(target=self.watch_roblox_updates, daemon=True).start())

        self.closing_players = False
        self.auto_start_timer = None
        if not grab_singleton_mutex():
            self.bar.configure(text="Multi-instance unavailable. Close Roblox before launching.")
            self.after(1000, self.retry_multi_instance)

        self.wizard = None
        if not self.cfg.get("onboarded"):
            if self.cfg["accounts"]:  # set up before the wizard existed: nothing to walk through
                self.cfg["onboarded"] = True
                self.persist()
            else:
                self.after(300, self.open_wizard)
        if self.cfg["settings"].get("auto_start") and any(a["enabled"] for a in self.cfg["accounts"]):
            self.auto_start_timer = self.after(2500, self.auto_start)
        if locked:
            self.after(600, lambda: self.warn_locked(*locked))
        self.after(4000, self.check_for_update)
        self.after(3000, self.presence_tick)  # Discord status (does nothing while off)

    def warn_locked(self, names, parts, backup):
        names = [self.shown_name(n) for n in names] + parts
        self.write_log(f"Windows couldn't unlock {len(names)} saved login(s). Add them again.", level="error")
        messagebox.showwarning(
            APP_TITLE, "Windows couldn't unlock these saved logins, so they were removed:\n\n"
            + "\n".join(f"• {n}" for n in names)
            + "\n\nThis can happen after moving to another PC or resetting your Windows password. "
            f"Add them again.\n\nYour old settings were kept in:\n{backup}", parent=self)

    # ---------------------------------------------------------------- layout
    def build_ui(self):

        # footer goes in first so it stays visible when the window is small
        foot = tk.Frame(self, bg=BG)
        foot.pack(side="bottom", fill="x", padx=px(14), pady=(px(0), px(8)))
        self.dot = tk.Label(foot, text="●", bg=BG, fg=FG_DIM, font=(FONT, 11))
        self.dot.pack(side="left")
        self.bar = tk.Label(foot, text="Idle", bg=BG, fg=FG_DIM, font=(FONT, 9), anchor="w")
        self.bar.pack(side="left", padx=(px(4), px(0)))
        # settings live behind the gear (bottom right)
        self.delay = tk.IntVar(value=self.cfg["settings"]["seconds_between_launches"])
        self.interval = tk.IntVar(value=self.cfg["settings"]["check_interval_sec"])
        self.settings_win = None
        ttk.Style(self).configure("Icon.TButton", font=(FONT, 13), padding=(px(8), px(0)))
        try:
            self.gear_img = gear_image(px(22)) if _PILImage else None
        except Exception:
            self.gear_img = None
        gear = {"image": self.gear_img} if self.gear_img else {"text": "⚙"}
        ttk.Button(foot, style="Icon.TButton", command=self.open_settings, cursor="hand2",
                   **gear).pack(side="right")
        try:
            self.stats_img = stats_image(px(22)) if _PILImage else None
        except Exception:
            self.stats_img = None
        chart = {"image": self.stats_img} if self.stats_img else {"text": "📊"}
        ttk.Button(foot, style="Icon.TButton", command=self.open_stats, cursor="hand2",
                   **chart).pack(side="right", padx=(0, px(6)))
        try:
            self.discord_img = discord_image(px(22)) if _PILImage else None
        except Exception:
            self.discord_img = None
        logo = {"image": self.discord_img} if self.discord_img else {"text": "Discord"}
        ttk.Button(foot, style="Icon.TButton", command=self.open_discord, cursor="hand2",
                   **logo).pack(side="right", padx=(0, px(6)))
        # packed last, so a long message is cut off instead of pushing the buttons out
        self.notice = tk.Label(foot, bg=BG, font=(FONT, 9), anchor="w")
        self.notice.pack(side="left", fill="x", expand=True, padx=px(14))
        self.notice.bind("<Button-1>", self.dismiss_problem)
        self.foot = foot  # the "update available" button goes here when there is one
        self.pulse_on = False

        # body: every control in a panel down the right; on the left the accounts list
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=px(14), pady=(px(12), px(10)))
        self.build_side_panel(body)
        mid = tk.Frame(body, bg=BG)
        mid.pack(side="left", fill="both", expand=True)

        # accounts card
        cols = ("on", "name", "game", "server", "status", "runtime", "pid")
        card_outer, card = make_card(mid)
        card_outer.pack(side="left", fill="both", expand=True)
        frame = tk.Frame(card, bg=CARD)
        frame.pack(fill="both", expand=True)  # header bar runs edge to edge of the card
        self.tree = ttk.Treeview(frame, columns=cols, show="headings", selectmode="extended",
                                 cursor="hand2", style="Flush.Treeview")  # rows can be grabbed and dragged
        for c, text, w, anchor in [("on", "", 40, "center"), ("name", "Username", 160, "w"),
                                   ("game", "Game", 330, "w"), ("server", "Server", 120, "w"),
                                   ("status", "Status", 300, "w"),
                                   ("runtime", "Runtime", 90, "center"),
                                   ("pid", "PID", 70, "center")]:
            self.tree.heading(c, text=text, anchor=anchor)
            self.tree.column(c, width=px(w), anchor=anchor, stretch=False)
        self.tree.column("game", minwidth=px(120))
        # The on/off tick, then Username. Server is shown inside the Game column;
        # Status is kept in the data (the row colour still follows it) but not shown
        self.tree.configure(displaycolumns=("on", "name", "game", "runtime", "pid"))
        self.tree.tag_configure("alt", background=ROW_ALT)
        for tag, color in [("good", GREEN), ("warn", YELLOW), ("bad", PINK), ("idle", FG_DIM)]:
            self.tree.tag_configure(tag, foreground=color)
        # Online dots, right of PID. A Treeview can only show images in its first column,
        # so they live in a narrow second list kept in step with this one (rows, order,
        # scrolling, selection): see sync_dots.
        self.dot_tree = ttk.Treeview(frame, show="tree headings", selectmode="none", cursor="hand2",
                                     style="Flush.Treeview")
        self.dot_tree.heading("#0", text="Online", anchor="center")
        self.dot_tree.column("#0", width=px(self.DOT_COL_W), minwidth=px(self.DOT_COL_W), stretch=False)
        self.dot_tree.tag_configure("alt", background=ROW_ALT)

        def scroll_both(*a):
            self.tree.yview(*a)
            self.dot_tree.yview(*a)

        def tree_scrolled(first, last):
            sy.set(first, last)
            if abs(self.dot_tree.yview()[0] - float(first)) > 1e-6:
                self.dot_tree.yview_moveto(first)

        def dots_scrolled(first, last):
            if abs(self.tree.yview()[0] - float(first)) > 1e-6:
                self.tree.yview_moveto(first)

        sy = ttk.Scrollbar(frame, orient="vertical", command=scroll_both)
        self.tree.configure(yscrollcommand=tree_scrolled)
        self.dot_tree.configure(yscrollcommand=dots_scrolled)
        sy.pack(side="right", fill="y")
        # one line, left to right: Username, tick, Game (as wide as its text), Runtime, PID,
        # Online; an empty list after them carries the header bar to the right edge
        self.tree.pack(side="left", fill="y")
        self.dot_tree.pack(side="left", fill="y")
        self.list_fill = ttk.Treeview(frame, columns=("x",), show="headings", selectmode="none",
                                      style="Flush.Treeview")
        self.list_fill.heading("x", text="")
        self.list_fill.column("x", width=1, minwidth=1, stretch=True)
        self.list_fill.pack(side="left", fill="both", expand=True)
        self.bind("<ButtonPress-1>", self.clear_outside_selection, add="+")
        self.bind("<ButtonRelease-1>", self.clear_after_button, add="+")
        self.bind("<FocusOut>", self.check_selection_focus, add="+")
        self.list_fill.bind("<MouseWheel>", lambda e: self.tree.yview_scroll(int(-e.delta / 120), "units"))
        self.list_frame = frame
        self.tree.bind("<<TreeviewSelect>>",
                       lambda e: self.dot_tree.selection_set(
                           [r for r in self.tree.selection() if self.dot_tree.exists(r)]), add="+")
        frame.bind("<Configure>", lambda e: self.fit_game_column(), add="+")
        self.dot_tree.bind("<ButtonPress-1>", self.dot_click)
        self.dot_tree.bind("<Double-1>", self.edit_clicked_account)
        self.tree.bind("<Double-1>", self.edit_clicked_account)
        self.tree.bind("<Delete>", lambda e: self.remove())
        self.tree.bind("<Control-a>", lambda e: (self.select_all(), "break")[1])
        self.tree.bind("<<TreeviewSelect>>", self.update_kill_label, add="+")
        # drag rows to reorder (also Ctrl+Up / Ctrl+Down)
        self.drag = None
        self.tree.bind("<ButtonPress-1>", self.drag_start, add="+")
        self.tree.bind("<B1-Motion>", self.drag_motion)
        self.tree.bind("<ButtonRelease-1>", self.drag_end, add="+")
        self.tree.bind("<Control-Up>", lambda e: (self.move_selected(-1), "break")[1])
        self.tree.bind("<Control-Down>", lambda e: (self.move_selected(1), "break")[1])

    def fit_game_column(self):
        """Game is as wide as its longest text (so Runtime, PID and Online sit right
        after it), but never so wide that they'd be pushed out of a narrow window."""
        import tkinter.font as tkfont
        if not hasattr(self, "_list_font"):
            self._list_font = tkfont.Font(font=(FONT, 11))
            self._head_font = tkfont.Font(font=(FONT, 10))
        texts = [self.tree.set(r, "game") for r in self.tree.get_children()]
        need = max([self._list_font.measure(t) for t in texts] + [self._head_font.measure("Game")]) + px(28)
        others = sum(self.tree.column(c, "width") for c in self.tree["displaycolumns"] if c != "game")
        room = self.list_frame.winfo_width() - others - px(self.DOT_COL_W) - px(24)
        want = max(px(120), min(need, room)) if room > 0 else need
        if abs(self.tree.column("game", "width") - want) > 1:
            self.tree.column("game", width=want)

    def build_side_panel(self, parent):
        """Every control, in a panel right of the accounts list: Start / Stop and Kill on
        top, then the account buttons, then Hide Username/PID."""
        side = tk.Frame(parent, bg=BG)
        side.pack(side="right", fill="y", padx=(px(12), 0))
        side.columnconfigure(0, weight=1, uniform="side")
        side.columnconfigure(1, weight=1, uniform="side")
        gap = px(6)

        def place(widget, row, col, span=1, top=0):
            widget.grid(row=row, column=col, columnspan=span, sticky="ew",
                        padx=(0 if col == 0 else gap // 2, 0 if col + span == 2 else gap // 2),
                        pady=(top, gap))

        self.start_btn = ttk.Button(side, text="Start", command=self.start)
        place(self.start_btn, 0, 0)
        self.stop_btn = ttk.Button(side, text="Stop", command=self.stop, state="disabled")
        place(self.stop_btn, 0, 1)
        self.kill_btn = ttk.Button(side, text="Kill Instance", command=self.kill_selected)
        place(self.kill_btn, 1, 0, span=2)

        tk.Label(side, text="ACCOUNTS", bg=BG, fg=FG, font=(FONT, 9), anchor="w").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(px(10), px(4)))
        self.add_btn = ttk.Button(side, text="Add  ▾", command=self.show_add_menu)
        place(self.add_btn, 3, 0)
        self.add_menu = DarkMenu(self)
        self.add_menu.add_command(label="Add With Cookie", command=self.add)
        self.add_menu.add_command(label="Log In With Browser", command=self.add_via_browser)
        buttons = [("Edit", self.edit), ("Remove", self.remove), ("On / Off", self.toggle),
                   ("Select All", self.select_all), ("Browser", self.open_browser)]
        for n, (text, cmd) in enumerate(buttons, start=1):
            button = ttk.Button(side, text=text, command=cmd)
            if cmd == self.select_all:
                self.select_all_btn = button
            place(button, 3 + n // 2, n % 2)
        place(ttk.Button(side, text="Launch Selected", command=self.rejoin_selected), 6, 0, span=2)
        positioning = DarkMenu(self)
        positioning.add_command(label="Save", command=lambda: self.position_windows(save=True))
        positioning.add_command(label="Deploy", command=lambda: self.position_windows(save=False))
        pos_btn = ttk.Button(side, text="Positioning  ▾", command=lambda: positioning.tk_popup(
            pos_btn.winfo_rootx(), pos_btn.winfo_rooty() + pos_btn.winfo_height()))
        place(pos_btn, 7, 0, span=2)

        self.hide_names = tk.BooleanVar(value=self.cfg["hide_usernames"])
        hide = tk.Label(side, text="  Hide Username/PID", font=(FONT, 9), bg=BG, fg=FG, compound="left",
                        image=self.box_on if self.hide_names.get() else self.box_off, cursor="hand2")
        hide.grid(row=8, column=0, columnspan=2, sticky="w", pady=(px(8), 0))

        def flip_hide(_e=None):
            self.hide_names.set(not self.hide_names.get())
            hide.configure(image=self.box_on if self.hide_names.get() else self.box_off)
            self.toggle_hide_names()

        self.flip_hide = flip_hide
        hide.bind("<Button-1>", flip_hide)

    # ---------------------------------------------------------- online dots
    def sync_dots(self):
        """Make the Online list match the accounts list: same rows, order and selection."""
        rows = self.tree.get_children()
        keep = set(rows)
        gone = [r for r in self.dot_tree.get_children() if r not in keep]
        if gone:
            self.dot_tree.delete(*gone)
        for i, r in enumerate(rows):
            tags = ("alt",) if i % 2 else ()
            if self.dot_tree.exists(r):
                self.dot_tree.item(r, image=self.presence_dot(r), tags=tags)
            else:
                self.dot_tree.insert("", "end", iid=r, image=self.presence_dot(r), tags=tags)
            self.dot_tree.move(r, "", i)
        self.dot_tree.selection_set([r for r in self.tree.selection() if self.dot_tree.exists(r)])
        self.dot_tree.yview_moveto(self.tree.yview()[0])

    def clear_account_selection(self):
        selected = self.tree.selection()
        if selected:
            self.tree.selection_remove(*selected)
            self.tree.focus("")

    def clear_outside_selection(self, e):
        # Account rows handle their own clicks. Buttons still need the selection
        # when their command runs on release.
        if e.widget not in (self.tree, self.dot_tree) and not isinstance(e.widget, ttk.Button):
            self.clear_account_selection()

    def clear_after_button(self, e):
        if isinstance(e.widget, ttk.Button) and e.widget is not self.select_all_btn:
            self.clear_account_selection()

    def check_selection_focus(self, e):
        # Focus also moves between controls on ordinary clicks. Wait for it to settle.
        if self.tree.selection():
            self.after_idle(self.clear_if_inactive)

    def clear_if_inactive(self):
        if not self.tk.call("focus", "-displayof", self._w):
            self.clear_account_selection()

    @staticmethod
    def account_row_at(tree, y):
        # Tk can report the last row one pixel below its visible rectangle.
        row = tree.identify_row(y)
        if row:
            box = tree.bbox(row)
            if box and y >= box[1] + box[3]:
                return tree.identify_row(y + 1)
        return row

    def click_account(self, row, state):
        """Click picks only this account, Ctrl+click adds or removes it, and Shift+click
        picks everything from the last clicked account to this one."""
        rows = self.tree.get_children()
        anchor = self.tree.focus()
        self.tree.focus_set()
        if state & 0x0001 and anchor in rows:  # Shift: the anchor stays put
            first, last = sorted((rows.index(anchor), rows.index(row)))
            self.tree.selection_set(rows[first:last + 1])
            return
        if state & 0x0004:  # Ctrl
            self.tree.selection_toggle(row)
        else:
            self.tree.selection_set((row,))
        self.tree.focus(row)

    def dot_click(self, e):
        """Same as a click on that account in the main list."""
        row = self.account_row_at(self.dot_tree, e.y)
        if row and self.tree.exists(row):
            self.click_account(row, e.state)
        else:
            self.clear_account_selection()
        return "break"

    def edit_clicked_account(self, e):
        self.drag = None
        row = self.account_row_at(e.widget, e.y)
        if row and self.tree.exists(row):
            if e.state & 0x0005:  # quick Shift / Ctrl clicks are for selecting
                self.click_account(row, e.state)
            else:
                self.edit([row])
            return "break"

    # ------------------------------------------------------------ reordering
    def drag_start(self, e):
        row = self.account_row_at(self.tree, e.y)
        if not row:
            self.drag = None
            self.clear_account_selection()
            if self.tree.identify_region(e.x, e.y) not in ("heading", "separator"):
                return "break"
            return
        self.drag = None
        if self.tree.identify_region(e.x, e.y) != "cell":
            return
        if e.state & 0x0005:  # Shift / Ctrl clicks are for selecting
            self.click_account(row, e.state)
        else:
            # Select on release, so dragging can move several selected accounts.
            self.drag = {"row": row, "moved": False}
            self.tree.focus_set()
        return "break"

    def drag_motion(self, e):
        if not self.drag:
            return None  # let the normal drag-select happen
        target = self.tree.identify_row(e.y)
        if not target:
            # dragged above/below the rows: pin to the first/last spot
            kids = self.tree.get_children()
            if not kids:
                return "break"
            target = kids[0] if e.y < self.tree.bbox(kids[0])[1] else kids[-1]
        sel = list(self.tree.selection())
        rows = sel if self.drag["row"] in sel else [self.drag["row"]]
        if target in rows:
            return "break"
        kids = list(self.tree.get_children())
        new_index = kids.index(target)
        for r in rows:
            self.tree.move(r, "", new_index)
        self.sync_dots()
        if not self.drag["moved"]:
            self.drag["moved"] = True
            self.tree.configure(cursor="sb_v_double_arrow")
        return "break"

    def drag_end(self, e):
        drag, self.drag = self.drag, None
        if drag and drag["moved"]:
            self.tree.configure(cursor="hand2")
            self.save_order()
        elif drag and self.account_row_at(self.tree, e.y) == drag["row"]:
            self.click_account(drag["row"], 0)

    def move_selected(self, step):
        sel = list(self.tree.selection())
        if not sel:
            return
        kids = list(self.tree.get_children())
        idx = sorted(kids.index(s) for s in sel)
        if (step < 0 and idx[0] == 0) or (step > 0 and idx[-1] == len(kids) - 1):
            return
        for i in (idx if step < 0 else reversed(idx)):
            self.tree.move(kids[i], "", i + step)
        self.sync_dots()
        self.tree.see(kids[idx[0] if step < 0 else idx[-1]])
        self.save_order()

    def save_order(self):
        """Store the list's current order (it's also the launch order)."""
        order = {iid: n for n, iid in enumerate(self.tree.get_children())}
        with self.lock:
            self.cfg["accounts"].sort(key=lambda a: order.get(a["id"], len(order)))
        self.persist()  # also redraws the row stripes

    def pulse(self):
        """Blink the LIVE dot while running."""
        if not self.engine:
            self.dot.configure(fg=FG_DIM)
            return
        self.pulse_on = not self.pulse_on
        self.dot.configure(fg=GREEN if self.pulse_on else "#1f6f55")
        self.after(700, self.pulse)

    # ------------------------------------------------------- shared w/ engine
    def snapshot_accounts(self):
        with self.lock:
            return [dict(a) for a in self.cfg["accounts"]]

    def get_settings(self):
        with self.lock:
            return dict(self.cfg["settings"])

    def patterns(self):
        return [re.compile(p, re.IGNORECASE) for p in self.cfg["disconnect_patterns"]]

    def post(self, *event):
        self.events.put(event)

    def drain(self):
        """Handle everything the background threads posted. One bad event must never stop
        the loop: statuses, Remote commands and alerts all arrive through it."""
        try:
            while True:
                try:
                    ev = self.events.get_nowait()
                except queue.Empty:
                    break
                try:
                    self.handle_event(ev)
                except Exception as exc:
                    self.event_failed(ev, exc)
            if self.engine and not self.engine.is_alive():
                self.engine = None
                self.set_running(False)
                self.reset_statuses()
        finally:
            self.after(50, self.drain)

    def event_failed(self, ev, exc):
        try:
            self.write_log(f"Something went wrong while handling {ev[0]} ({type(exc).__name__}: {exc}).",
                           level="error")
        except Exception:
            pass

    def report_callback_exception(self, exc, val, tb):
        """Tk prints these to a console the installed app doesn't have."""
        self.event_failed(("a click or timer",), val)

    def handle_event(self, ev):
        """Never open a dialog from here: it would hold up every later event until someone
        at the PC answers it. Use after(0, ...), which runs outside the event loop."""
        if ev[0] == "status":
            _, acc_id, text, pid = ev
            if not self.engine:
                return  # auto-rejoin is off: statuses stay Idle
            self.status_text[acc_id] = text
            if pid != "keep":
                self.pids[acc_id] = pid
            self.update_row(acc_id)
        elif ev[0] == "log":
            self.write_log(ev[1], ev[2], ev[3] if len(ev) > 3 else None)
        elif ev[0] == "roblox_version":
            self.roblox_version_seen(*ev[1:])
        elif ev[0] == "game_name":
            _, place, name = ev
            with self.lock:
                self.cfg["game_names"][place] = name
            self.persist()  # saved, and the list redraws with the name
        elif ev[0] == "rename":
            _, acc_id, name = ev
            with self.lock:
                a = self.find(acc_id)
                old = a and a["name"]
                if a:
                    a["name"] = name
            if old and old != name:
                self.persist()
        elif ev[0] == "browser_login":
            _, acc_id, got = ev
            self.after(0, lambda a=acc_id, g=got: self.finish_browser_login(a, g))
        elif ev[0] == "stat":
            _, kind, acc_id, pid = ev
            if kind == "down":
                self.stat_store.disconnect(acc_id)
                self.down_since.setdefault(acc_id, (time.time(), pid))
                self.in_game_since.pop(acc_id, None)  # that stretch is over
            elif kind == "fail":
                self.stat_store.failed(acc_id)
        elif ev[0] == "update":
            self.show_update(ev[1], ev[2])
        elif ev[0] == "update_progress":
            self.update_progress.configure(value=ev[1])
            self.update_status.configure(text=f"{ev[1]}%" if ev[1] < 100 else "Verifying…")
        elif ev[0] == "update_ready":
            self.quit_app()
        elif ev[0] == "update_failed":
            self.update_win.destroy()
            self.after(0, lambda: messagebox.showerror("NeverIdle update", ev[1], parent=self))
        elif ev[0] == "player_error":
            if getattr(self, "_player_error", None) != ev[1]:
                self._player_error = ev[1]
                self.after(0, lambda: messagebox.showerror("Roblox Version", ev[1], parent=self))
        elif ev[0] == "launch_skipped":
            self.after(0, lambda: self.launch_skipped(ev[1]))
        elif ev[0] == "web_cmd":
            self.after(0, lambda: self.web_command(*ev[1:]))
        elif ev[0] == "players_closed":
            self.after(0, lambda: self.players_closed(ev[1], ev[2]))
        elif ev[0] == "alert":
            self.discord_alert(*ev[1:])
        elif ev[0] == "client_change":
            self.client_change(*ev[1:])
        elif ev[0] == "discord_sent":
            self.discord_sent(*ev[1:])
        elif ev[0] == "remote_pair":
            self.on_remote_pair(*ev[1:])
        elif ev[0] == "window":
            _, acc_id, pid = ev
            if self.pids.get(acc_id) == self.win_pid.get(acc_id):
                self.pids.pop(acc_id, None)
            self.win_pid[acc_id] = pid
            self.update_runtime(acc_id)
            if self.tree.exists(acc_id):
                self.tree.set(acc_id, "pid", self.display_pid(self.shown_pid(acc_id)))
        elif ev[0] == "tray":
            if ev[1] == "show":
                self.show_from_tray()
            else:  # Quit from the tray menu: asked for outright, so no "are you sure"
                self.after(0, self.quit_app)
        elif ev[0] == "presence":
            _, acc_id, state = ev
            self.presence[acc_id] = state
            if self.dot_tree.exists(acc_id):
                self.dot_tree.item(acc_id, image=self.dots[state])

    # ------------------------------------------------------------------- view
    def shown_name(self, name):
        """The name to show on screen: 'Account 3' instead of the username when hidden."""
        if not name or not self.cfg.get("hide_usernames"):
            return name
        for i, a in enumerate(self.snapshot_accounts()):
            if a["name"] == name:
                return f"Account {i + 1}"
        return "Account"

    def display_pid(self, pid):
        return "" if self.cfg.get("hide_usernames") else (pid or "")

    def toggle_hide_names(self):
        with self.lock:
            self.cfg["hide_usernames"] = self.hide_names.get()
        self.persist()  # redraws the list
        self.show_problem()

    def write_log(self, text, name=None, level=None):
        level = level if level in LOG_LEVELS else log_level(text)
        self.activity.add(level, name, text)
        if level in ("error", "warning"):
            self.last_problem = (time.strftime("%H:%M"), level, name, text)
            self.show_problem()

    def show_problem(self):
        """The latest warning or error, in the footer until it's clicked away."""
        if not self.last_problem:
            self.notice.configure(text="", cursor="")
            return
        at, level, name, text = self.last_problem
        who = f"{self.shown_name(name)}: " if name else ""
        self.notice.configure(text=f"{at}  {who}{' '.join(str(text).split())}", cursor="hand2",
                              fg=PINK if level == "error" else YELLOW)

    def dismiss_problem(self, _event=None):
        self.last_problem = None
        self.show_problem()

    def game_label(self, a):
        if not a.get("place_id"):
            return "(none)"
        # the game's name once it's been looked up (place ID until then)
        return self.cfg["game_names"].get(str(a["place_id"])) or a["place_id"]

    @staticmethod
    def server_label(a):
        if not a.get("place_id"):
            return ""
        return "Private Server" if a.get("link_code") else "Public Server"

    def game_server_label(self, a):
        """Game name with its server kind: "Bee Swarm Simulator (Private Server)"."""
        server = self.server_label(a)
        return f"{self.game_label(a)} ({server})" if server else str(self.game_label(a))

    def fetch_game_names(self):
        """Look up names for games not seen before, in the background (once each)."""
        if not hasattr(self, "names_asked"):
            self.names_asked = set()
        todo = {str(a["place_id"]) for a in self.snapshot_accounts() if a.get("place_id")}
        todo -= set(self.cfg["game_names"]) | self.names_asked
        if not todo:
            return
        self.names_asked |= todo

        def worker():
            for place in todo:
                try:
                    self.post("game_name", place, fetch_game_name(place))
                except Exception:
                    self.names_asked.discard(place)  # try again next time the list redraws

        threading.Thread(target=worker, daemon=True).start()

    STATUS_ICON = {"good": "●", "warn": "◐", "bad": "▲", "idle": "○"}
    PRESENCE_COLORS = {"game": "#22c55e", "online": "#3b82f6", "offline": None}

    DOT_COL_W = 70  # width of the Online column

    def make_dot(self, color):
        """Round dot image for the Online column (blank = offline). As wide as the column,
        dot in the middle: a Treeview image can't be centred any other way."""
        w, h, d = px(self.DOT_COL_W) - px(8), px(16), px(10)
        img = tk.PhotoImage(width=w, height=h)
        if color:
            cx, cy, r = (w - 1) / 2, (h - 1) / 2, d / 2
            for y in range(h):
                for x in range(int(cx - r) - 1, int(cx + r) + 2):
                    if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                        img.put(color, (x, y))
        return img

    def make_checkbox(self, checked):
        """Checkbox image: white box, or blue box with a white checkmark."""
        n = px(16)
        img = tk.PhotoImage(width=n, height=n)
        fill, edge = (ACCENT, ACCENT) if checked else ("#f3f3f3", "#858585")
        img.put(fill, to=(0, 0, n, n))
        for i in range(n):  # 1px border
            for x, y in ((i, 0), (i, n - 1), (0, i), (n - 1, i)):
                img.put(edge, (x, y))
        if checked:  # two strokes: down-right, then up-right
            pts = [(0.24, 0.52), (0.42, 0.70), (0.78, 0.30)]
            w = max(1, round(n / 9))
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                steps = n * 2
                for k in range(steps + 1):
                    x = (x1 + (x2 - x1) * k / steps) * n
                    y = (y1 + (y2 - y1) * k / steps) * n
                    for dx in range(w):
                        for dy in range(w):
                            xi, yi = int(x) + dx, int(y) + dy
                            if 0 < xi < n - 1 and 0 < yi < n - 1:
                                img.put("#ffffff", (xi, yi))
        return img

    def make_radio(self, checked):
        """Radio image: white circle, or blue circle with a white dot. Without Pillow the
        checkbox squares stand in."""
        if not _PILImage:
            return self.make_checkbox(checked)
        n, ss = px(16), 4
        img = _PILImage.new("RGBA", (n * ss, n * ss), (0, 0, 0, 0))
        d = _PILDraw.Draw(img)
        fill, edge = (ACCENT, ACCENT) if checked else ("#f3f3f3", "#858585")
        d.ellipse((0, 0, n * ss - 1, n * ss - 1), fill=fill, outline=edge, width=ss)
        if checked:
            k = n * ss * 0.3
            d.ellipse((k, k, n * ss - 1 - k, n * ss - 1 - k), fill="#ffffff")
        return _PILTk.PhotoImage(img.resize((n, n), _PILImage.LANCZOS))

    def style_indicators(self):
        """ttk checkboxes and radio buttons (Edit account, Settings...) draw the same boxes
        as the home screen, instead of Tk's tiny built-in ones."""
        s = ttk.Style(self)

        def spaced(img):  # the same image with clear space on its right, before the text
            out = tk.PhotoImage(width=img.width() + px(8), height=img.height())
            out.tk.call(out, "copy", img)
            return out

        self.indicator_imgs = [spaced(i) for i in (self.box_off, self.box_on,
                                                   self.make_radio(False), self.make_radio(True))]
        c_off, c_on, r_off, r_on = self.indicator_imgs
        s.element_create("NI.check", "image", c_off, ("selected", c_on), sticky="")
        s.element_create("NI.radio", "image", r_off, ("selected", r_on), sticky="")
        for style, kind in (("TCheckbutton", "Checkbutton"), ("TRadiobutton", "Radiobutton")):
            s.layout(style, [(f"{kind}.padding", {"sticky": "nswe", "children": [
                ("NI.check" if kind == "Checkbutton" else "NI.radio", {"side": "left", "sticky": ""}),
                (f"{kind}.label", {"side": "left", "sticky": "nswe"})]})])
            s.configure(style, font=(FONT, 10), padding=(0, px(2)))

    def presence_dot(self, acc_id):
        return self.dots[self.presence.get(acc_id, "offline")]

    def row_status(self, a):
        return self.status_text.get(a["id"], "Idle" if a["enabled"] else "Disabled")

    def row_values(self, a):
        status = self.row_status(a)
        return ("✓" if a["enabled"] else "", self.shown_name(a["name"]), self.game_server_label(a), self.server_label(a),
                f"{self.STATUS_ICON[status_tag(status)]}  {status}",
                self.runtime_text(a["id"]), self.display_pid(self.shown_pid(a["id"])))

    def shown_pid(self, acc_id):
        """This account's Roblox window: the one auto-rejoin launched, else whatever window
        the scanner found open for it (so it's filled in as soon as the app opens)."""
        return self.pids.get(acc_id) or self.win_pid.get(acc_id)

    def runtime_text(self, acc_id):
        """How long this account's current Roblox window has been open (resets on rejoin)."""
        pid = self.shown_pid(acc_id)
        if not pid:
            return ""
        started = self.pid_started.get(pid)
        if started is None:
            try:
                started = self.pid_started[pid] = psutil.Process(pid).create_time()
            except psutil.Error:
                return ""
        return fmt_dur(time.time() - started)

    def window_started(self, acc_id):
        """When this account's current Roblox window opened (None if it has none)."""
        pid = self.shown_pid(acc_id)
        if not pid:
            return None
        if pid not in self.pid_started:
            try:
                self.pid_started[pid] = psutil.Process(pid).create_time()
            except psutil.Error:
                return None
        return self.pid_started[pid]

    def update_runtime(self, acc_id=None):
        for i in ([acc_id] if acc_id else self.tree.get_children()):
            if self.tree.exists(i):
                self.tree.set(i, "runtime", self.runtime_text(i))

    def recover_fps(self):
        """Recover paused windows without making the UI wait on a process scan."""
        try:
            resume_all_roblox()
        except Exception:
            pass
        finally:
            self.fps_ready.set()

    def sync_fps_caps(self):
        """Every 2 s: hand the FPS limiter each capped account's current Roblox window."""
        if not self.fps_ready.is_set():
            self.after(250, self.sync_fps_caps)
            return
        want = {}
        for a in self.snapshot_accounts():
            cap, pid = a.get("fps_cap", 0), self.shown_pid(a["id"])
            if cap and pid:
                want[pid] = cap
        try:
            self.fps_limiter.set(want)
        except Exception:
            pass
        self.after(2000, self.sync_fps_caps)

    def tick_runtimes(self):
        """Keep the runtime column counting up."""
        self.update_runtime()
        if len(self.pid_started) > 200:  # forget windows that are long gone
            live = set(self.pids.values()) | set(self.win_pid.values())
            self.pid_started = {p: t for p, t in self.pid_started.items() if p in live}
        self.after(15000, self.tick_runtimes)

    # ---------------------------------------------------------------- statistics
    def tick_stats(self):
        """Every 5s: add time in game, update in-game stretches, spot finished rejoins."""
        now = time.time()
        dt = min(now - self._stats_tick, 60)  # PC slept: don't count the gap
        self._stats_tick = now
        running = self.engine is not None
        for a in self.snapshot_accounts():
            i = a["id"]
            in_game = self.presence.get(i) == "game"
            if in_game:
                if i not in self.in_game_since:
                    # already in game when first seen (e.g. the app was just opened):
                    # count from when its window opened, not from now
                    pid = self.pids.get(i) or self.win_pid.get(i)
                    started = self.pid_started.get(pid)
                    if pid and started is None:
                        try:
                            started = self.pid_started[pid] = psutil.Process(pid).create_time()
                        except psutil.Error:
                            started = None
                    self.in_game_since[i] = min(started or now, now)
                since = self.in_game_since[i]
                self.stat_store.longest_at_least(i, now - since)
                down = self.down_since.get(i)
                # back in game in a NEW window: the rejoin worked
                if down and self.win_pid.get(i) not in (None, down[1]):
                    self.stat_store.rejoined(i, now - down[0])
                    del self.down_since[i]
            else:
                self.in_game_since.pop(i, None)
            expected = running and a["enabled"]
            self.stat_store.add_time(i, dt if in_game else 0, dt if expected else 0,
                                     dt if expected and in_game else 0)
        if now - self._stats_saved > 60:
            self._stats_saved = now
            self.stat_store.save()
        self.after(5000, self.tick_stats)

    def stats_rows(self):
        """(account, today's numbers, session secs, longest secs, last disconnect) per account."""
        now = time.time()
        rows = []
        for a in self.snapshot_accounts():
            i = a["id"]
            day = self.stat_store.data["days"].get(StatsStore.today(), {}).get(
                i, {"play": 0, "expected": 0, "up": 0, "ok": 0, "fail": 0, "rec": 0})
            since = self.in_game_since.get(i)
            rows.append((a, day, now - since if since else None,
                         self.stat_store.data["longest"].get(i, 0),
                         self.stat_store.data["last_dc"].get(i)))
        return rows

    STATS_COLUMNS = ("name", "session", "play", "ok", "fail", "uptime", "last", "longest", "rec")

    def stats_summary(self):
        """The statistics as display text: (summary {key: (value, subtitle)}, per-account rows).
        Used by the Statistics window AND Remote, so both always show the same."""
        rows = self.stats_rows()
        tot = {k: sum(r[1][k] for r in rows) for k in ("play", "expected", "up", "ok", "fail", "rec")}
        v = {}
        v["session"] = ((fmt_dur(time.time() - self.session_started), "since you pressed start")
                        if self.session_started else ("Idle", "press start to begin"))
        in_now = sum(1 for r in rows if r[2] is not None)
        v["play"] = (fmt_dur(tot["play"]), f"{in_now} in game")
        v["ok"] = (str(tot["ok"]), "back in game after a disconnect")
        v["fail"] = (str(tot["fail"]), "attempts that didn't get back in")
        v["uptime"] = (fmt_pct(tot["up"], tot["expected"]), "in game while auto-rejoin was on")
        last = max((r for r in rows if r[4]), key=lambda r: r[4], default=None)
        v["last"] = ((fmt_ago(last[4]), self.shown_name(last[0]["name"])) if last
                     else ("never", ""))
        best = max(rows, key=lambda r: max(r[3], r[2] or 0), default=None)
        best_s = max(best[3], best[2] or 0) if best else 0
        v["longest"] = ((fmt_dur(best_s), self.shown_name(best[0]["name"])) if best_s
                        else ("—", ""))
        v["rec"] = ((fmt_dur(tot["rec"] / tot["ok"], seconds=True), "disconnect → back in game")
                    if tot["ok"] else ("—", "no rejoins yet"))
        per = []
        for a, day, session, longest, last_dc in rows:
            per.append({
                "name": self.shown_name(a["name"]), "in_game": session is not None,
                "session": fmt_dur(session) if session is not None else "—",
                "play": fmt_dur(day["play"]) if day["play"] >= 1 else "—",
                "ok": day["ok"], "fail": day["fail"], "uptime": fmt_pct(day["up"], day["expected"]),
                "last": fmt_ago(last_dc),
                "longest": fmt_dur(max(longest, session or 0)) if (longest or session) else "—",
                "rec": fmt_dur(day["rec"] / day["ok"], seconds=True) if day["ok"] else "—"})
        return v, per

    STATS_LABELS = [("session", "Current Session Uptime", "accent"), ("play", "Total Playtime Today", "cyan"),
                    ("ok", "Successful Rejoins", "good"), ("fail", "Failed Rejoins", "bad"),
                    ("uptime", "Connection Uptime", "good"), ("last", "Last Disconnect", "warn"),
                    ("longest", "Longest Uninterrupted Session", "cyan"), ("rec", "Average Recovery Time", "accent")]

    # ---------------------------------------------------------------- discord
    def discord_alert(self, kind, name, detail=None):
        """An engine event: post it to the webhook if that alert is turned on."""
        d = self.cfg["discord"]
        if not d["webhook"] or not d["events"].get(kind) or kind not in ALERT_KINDS:
            return
        try:
            hook = decrypt_cookie(d["webhook"])
        except Exception:
            return
        label, _hint, color, _default, ping = ALERT_KINDS[kind]
        host = socket.gethostname()
        if name:
            embed = {"title": self.shown_name(name), "description": detail or label,
                     "color": color, "footer": {"text": host}}
        else:
            embed = {"title": label, "description": detail, "color": color,
                     "footer": {"text": f"NeverIdle on {host}"}}
        payload = {"username": "NeverIdle", **webhook_avatar(), "allowed_mentions": {"parse": []},
                   "embeds": [embed]}
        if ping:
            content, allowed = mention_text(d["mention"])
            if content:
                payload["content"], payload["allowed_mentions"] = content, allowed
        if not getattr(self, "discord_alerts", None):
            self.discord_alerts = DiscordAlerts(self)
        self.discord_alerts.send(hook, payload)

    def client_change(self, name, *details):
        """Group a burst of related changes, without delaying urgent game alerts."""
        now = time.monotonic()
        self.client_notices = {key: until for key, until in self.client_notices.items() if until > now}
        for detail in details:
            key = (name, detail)
            if key in self.client_notices:
                continue
            self.client_notices[key] = now + 90
            self.write_log(detail, name, "warning")
            if not self.pending_client_changes:
                self.after(1500, self.flush_client_changes)
            self.pending_client_changes.append((name, detail))

    def flush_client_changes(self):
        pending, self.pending_client_changes = self.pending_client_changes, []
        lines = [f"{self.shown_name(name)} — {detail}" if name else detail for name, detail in pending]
        self.discord_alert("client_change", None, "\n".join(lines)[:4000])

    def roblox_version_seen(self, version, build=""):
        """The version Roblox serves now. When it changes: log it and send Roblox Updated.
        The first version ever seen is only remembered (that's not an update)."""
        d = self.cfg["discord"]
        old = d.get("seen_version")
        previous_build = d.get("seen_build")
        if version == old and build == previous_build:
            return
        d["seen_version"] = version
        d["seen_build"] = build
        self.persist()
        if not old or (version == old and not previous_build):
            return
        if version == old:
            detail = f"Roblox changed the production build for {version} from {previous_build} to {build}."
            self.write_log(detail, None, "info")
            self.discord_alert("roblox_update", None, detail)
            return
        self.write_log(f"Roblox updated to {version} (was {old}).", None, "info")
        self.discord_alert("roblox_update", None,
                           f"Roblox **{version}** is out (was {old}).")

    def discord_sent(self, done, ok, why):
        """A test message went out (or didn't): say so in the Discord window."""
        lbl = getattr(self, "discord_status", None)
        if done == "test" and lbl and lbl.winfo_exists():
            lbl.configure(text="Sent - check your channel. ✓" if ok else f"Didn't send: {why}.",
                          fg=GREEN if ok else PINK)

    def presence_tick(self):
        """Refresh the Discord status every 15 s."""
        self.update_presence()
        self.after(15000, self.presence_tick)

    def update_presence(self):
        """What the Discord profile shows (nothing when the status is off).
        "Rejoining <game>" (or "Rejoining Multiple Games") / "Running N accounts" / time since Start."""
        if self.cfg["discord"]["presence"] and DISCORD_APP_ID:
            if not getattr(self, "discord_rpc", None):
                self.discord_rpc = DiscordPresence()
            enabled = [a for a in self.snapshot_accounts() if a["enabled"]]
            in_game = [a for a in enabled if self.presence.get(a["id"]) == "game"]
            places = {str(a["place_id"]) for a in (in_game or enabled) if a.get("place_id")}
            self.refresh_live_names(places)
            if len(places) > 1:
                details = "Rejoining Multiple Games"
            elif places:
                place = next(iter(places))
                details = f"Rejoining {self.cfg['game_names'].get(place) or 'Roblox'}"
            else:
                details = "Rejoining Roblox"
            n = len(in_game)
            state = f"Running {n} account{'s' if n != 1 else ''}"
            # the timer counts from the longest-running window (the top of the Runtime column)
            starts = [t for t in (self.window_started(a["id"]) for a in enabled) if t]
            start = min(starts) if starts else (self.session_started if self.engine else None)
            self.discord_rpc.set((details[:128], state, start))
        elif getattr(self, "discord_rpc", None):
            self.discord_rpc.set(None)

    def refresh_live_names(self, places):
        """Games rename themselves often ("[UPD] ..."): re-read the names of the games being
        played every 5 minutes so the Discord status shows what the game is called right now."""
        if not hasattr(self, "names_fresh"):
            self.names_fresh = {}
        now = time.time()
        todo = [p for p in places if now - self.names_fresh.get(p, 0) > 300]
        if not todo:
            return
        for p in todo:
            self.names_fresh[p] = now

        def worker():
            for place in todo:
                try:
                    name = fetch_game_name(place)
                except Exception:
                    self.names_fresh[place] = 0  # try again on the next tick
                    continue
                if name != self.cfg["game_names"].get(place):
                    self.post("game_name", place, name)

        threading.Thread(target=worker, daemon=True).start()

    def open_discord(self):
        """The Discord window (button with the Discord logo, bottom right)."""
        old = getattr(self, "discord_win", None)
        if old and old.winfo_exists():
            old.lift()
            return
        win = self.discord_win = tk.Toplevel(self)
        win.withdraw()
        win.title("Discord")
        win.resizable(False, False)
        win.transient(self)
        body = ttk.Frame(win, padding=px(16))
        body.pack(fill="both", expand=True)
        d = self.cfg["discord"]

        def check(parent, label, data, key, after=None):
            value = tk.BooleanVar(value=data[key])

            def save_check():
                with self.lock:
                    data[key] = value.get()
                self.persist()
                if after:
                    after()

            return ttk.Checkbutton(parent, text=label, variable=value, command=save_check)

        presence = check(body, "Rich Discord Presence", d, "presence", self.update_presence)
        presence.pack(anchor="w")
        if not DISCORD_APP_ID:
            presence.state(["disabled"])

        tools = ttk.Frame(body)
        tools.pack(fill="x", pady=(px(14), 0))
        ttk.Label(tools, text="Webhook URL").pack(side="left")
        row = ttk.Frame(tools)
        row.pack(side="right", padx=(px(16), 0))
        url = ttk.Entry(body, width=60)
        url.pack(fill="x", pady=(px(6), 0), ipady=px(2))
        status = self.discord_status = tk.Label(body, text="", bg=BG, fg=FG_DIM, font=(FONT, 9),
                                                wraplength=px(400), justify="left")

        def save(_e=None):
            text = url.get().strip()
            if not text and d["webhook"]:
                return
            if not WEBHOOK_RE.fullmatch(text):
                status.configure(text="Invalid webhook URL.", fg=PINK)
                return
            with self.lock:
                d["webhook"] = encrypt_cookie(text)
            self.persist()
            url.delete(0, "end")
            status.configure(text="Saved.", fg=GREEN)

        def test():
            if not d["webhook"]:
                status.configure(text="Save a webhook URL first.", fg=PINK)
                return
            if not getattr(self, "discord_alerts", None):
                self.discord_alerts = DiscordAlerts(self)
            content, allowed = mention_text(d["mention"])
            payload = {"username": "NeverIdle", **webhook_avatar(),
                       "allowed_mentions": allowed or {"parse": []},
                       "embeds": [{"title": "NeverIdle", "color": 0xE6E6E6,
                                   "description": "TEST",
                                   "footer": {"text": socket.gethostname()}}]}
            if content:
                payload["content"] = content
            status.configure(text="Sending…", fg=FG_DIM)
            self.discord_alerts.send(decrypt_cookie(d["webhook"]), payload, done="test")

        def remove():
            if d["webhook"] and messagebox.askyesno(APP_TITLE, "Remove the webhook? No more alerts "
                                                               "will be sent.", parent=win):
                with self.lock:
                    d["webhook"] = ""
                self.persist()
                url.delete(0, "end")
                status.configure(text="Removed.", fg=FG_DIM)

        url.bind("<Return>", save)
        ttk.Button(row, text="Save", command=save).pack(side="left", padx=(px(6), 0))
        ttk.Button(row, text="Send Test", command=test).pack(side="left", padx=(px(6), 0))
        ttk.Button(row, text="Remove", command=remove, style="Danger.TButton").pack(side="left", padx=(px(6), 0))
        status.pack(anchor="w", pady=(px(4), 0))

        ping_row = ttk.Frame(body)
        ping_row.pack(fill="x", pady=(px(6), 0))
        ttk.Label(ping_row, text="Ping (User ID or & Role ID)").pack(side="left")
        mention = ttk.Entry(ping_row, width=24)
        mention.insert(0, d["mention"])
        mention.pack(side="right", padx=(px(16), 0), ipady=px(2))
        m_note = tk.Label(body, text="", bg=BG, fg=FG_DIM, font=(FONT, 9))
        m_note.pack(anchor="e")

        def save_mention(_e=None):
            text = mention.get().strip()
            if text and not mention_text(text)[0]:
                m_note.configure(text="Invalid ID.", fg=PINK)
                return
            if text != d["mention"]:
                with self.lock:
                    d["mention"] = text
                self.persist()
                m_note.configure(text="Saved." if text else "No ping.", fg=GREEN if text else FG_DIM)

        mention.bind("<FocusOut>", save_mention)
        mention.bind("<Return>", save_mention)

        ttk.Label(body, text="Alerts").pack(anchor="w", pady=(px(6), 0))
        alerts = ttk.Frame(body)
        alerts.pack(fill="x")
        alerts.columnconfigure(0, weight=1)
        for i, (kind, (label, _hint, _color, _default, ping)) in enumerate(ALERT_KINDS.items()):
            option = check(alerts, label + (" (Ping)" if ping else ""), d["events"], kind)
            option.grid(row=i // 2, column=i % 2, sticky="w", pady=(px(6), 0))

        foot = ttk.Frame(body)
        foot.pack(fill="x", pady=(px(14), 0))

        def done():
            save_mention()
            win.destroy()

        ttk.Button(foot, text="Done", command=done).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", done)
        win.bind("<Escape>", lambda e: done())
        win.update_idletasks()
        self.centre_on(win, self)
        win.deiconify()
        dark_titlebar(win)

    def monitor_summary(self, monitor):
        """One display format for the desktop and paired Remote clients."""
        snap = monitor.latest()
        if not snap:
            return None
        t, hist = snap["totals"], monitor.history()
        owner = {}
        for a in self.snapshot_accounts():
            pid = self.shown_pid(a["id"])
            if pid:
                owner[pid] = self.shown_name(a["name"])
        n = t["clients"]
        gb = t["pc_total"] / 1024 ** 3
        vals = {"clients": (str(n), f"{len(owner)} managed" if n else ""),
                "cpu": (fmt_cpu(t["cpu"]), f"PC  {t['pc_cpu']:.0f}%"),
                "mem": (fmt_bytes(t["mem"]), f"PC  {t['pc_mem']:.0f}% of {gb:.0f} GB"),
                "commit": (fmt_bytes(t["commit"]), ""),
                "gpu": ((f"{t['gpu']:.0f}%", f"VRAM  {fmt_bytes(t['vram'])}") if t["has_gpu"]
                        else ("—", "")),
                "io": (fmt_bytes(t["io"], rate=True),
                       f"Read {fmt_bytes(t['read'], True)}  ·  Write {fmt_bytes(t['write'], True)}")}
        rows = sorted(snap["rows"], key=lambda r: (r["pid"] not in owner, owner.get(r["pid"], ""), r["pid"]))
        clients = []
        for r in rows:
            name = owner.get(r["pid"], "Not NeverIdle's")
            state = "In game" if r["game"] else "Starting…"
            tag = ("good" if r["game"] else "warn") if r["pid"] in owner else "idle"
            clients.append((tag, (
                name, state, self.display_pid(r["pid"]), fmt_cpu(r["cpu"]), fmt_bytes(r["mem"]),
                fmt_bytes(r["commit"]), fmt_cpu(r["gpu"]), fmt_bytes(r["vram"]), fmt_bytes(r["read"], True),
                fmt_bytes(r["write"], True), fmt_dur(time.time() - r["started"]))))
        return {"values": vals, "rows": clients,
                "history": {k: [h[k] for h in hist] for k in ("cpu", "mem", "gpu", "io")}}

    def open_stats(self):
        """Information window behind the chart button (bottom right, next to the gear):
        a Statistics tab (rejoins, uptime, playtime) and a Monitor tab (what each Roblox
        client uses right now: CPU, memory, GPU, I/O)."""
        if self.stats_win and self.stats_win.winfo_exists():
            self.stats_win.lift()
            return
        win = self.stats_win = tk.Toplevel(self)
        win.withdraw()
        win.title("Information")
        win.transient(self)
        win.minsize(px(820), px(460))
        body = ttk.Frame(win, padding=px(16))
        body.pack(fill="both", expand=True)
        monitor = ResourceMonitor()
        monitor.start()
        win.bind("<Destroy>", lambda e: e.widget is win and monitor.stop())

        # ---- tab bar: flat buttons, the open one filled blue
        bar = tk.Frame(body, bg=BG)
        bar.pack(fill="x", pady=(0, px(12)))
        pages, tabs = {}, {}
        state = {"tab": "stats"}

        def show(tab):
            state["tab"] = tab
            for k, (lbl, page) in tabs.items():
                on = k == tab
                lbl.configure(bg=HILITE if on else BTN, fg=FG if on else FG_DIM,
                              highlightbackground=HILITE if on else BORDER)
                if k in icons:
                    lbl.configure(image=icons[k][0 if on else 1])
                (page.pack if on else page.pack_forget)(**({"fill": "both", "expand": True} if on else {}))
            reset_btn.pack_forget()
            if tab == "stats":
                reset_btn.pack(side="right", padx=(0, px(8)))

        content = tk.Frame(body, bg=BG)
        content.pack(fill="both", expand=True)
        icons = {}
        if _PILImage:  # white on the open tab, grey on the other
            try:
                for key, draw in (("stats", stats_image), ("monitor", pulse_image)):
                    icons[key] = (draw(px(16), FG), draw(px(16), FG_DIM))
            except Exception:
                icons = {}
        win.tab_icons = icons  # keep references, or Tk shows nothing
        for key, text in (("monitor", "Monitor"), ("stats", "Statistics")):
            lbl = tk.Label(bar, text=("  " + text) if icons else text, font=(FONT, 10), bg=BTN,
                           fg=FG_DIM, cursor="hand2", compound="left", padx=px(16), pady=px(6),
                           highlightthickness=1, highlightbackground=BORDER)
            lbl.pack(side="left", padx=(0, px(6)))
            lbl.bind("<Button-1>", lambda e, k=key: show(k))
            pages[key] = tk.Frame(content, bg=BG)
            tabs[key] = (lbl, pages[key])

        def card_grid(parent, spec, per_row, spark=()):
            """Summary cards: value, label, subtitle, and a small history line for keys in spark."""
            grid = tk.Frame(parent, bg=BG)
            grid.pack(fill="x", pady=(0, px(10)))
            cards = {}
            for n, (key, label) in enumerate(spec):
                outer, inner = make_card(grid)
                outer.grid(row=n // per_row, column=n % per_row, sticky="nsew", padx=px(4), pady=px(4))
                value = tk.Label(inner, text="—", bg=CARD, fg=FG_DIM, font=(FONT, 17), anchor="w")
                value.pack(fill="x", padx=px(10), pady=(px(6), 0))
                detail = key in ("play", "last", "longest", "clients", "cpu", "mem", "gpu", "io")
                tk.Label(inner, text=label, bg=CARD, fg=FG_DIM, font=(FONT, 9), anchor="w").pack(
                    fill="x", padx=px(10), pady=(0, 0 if detail else px(6)))
                sub = None
                if detail:
                    sub = tk.Label(inner, text="", bg=CARD, fg=FG_DIM, font=(FONT, 8), anchor="w")
                    sub.pack(fill="x", padx=px(10), pady=(0, px(6) if key not in spark else 0))
                line = None
                if key in spark:
                    line = tk.Canvas(inner, height=px(26), bg=CARD, highlightthickness=0, bd=0)
                    line.pack(fill="x", padx=px(10), pady=(px(2), px(8)))
                cards[key] = (value, sub, line)
            for c in range(per_row):
                grid.columnconfigure(c, weight=1, uniform="card")
            return cards

        def table(parent, cols, height=8):
            outer, card = make_card(parent)
            outer.pack(fill="both", expand=True)
            tree = ttk.Treeview(card, columns=[c[0] for c in cols], show="headings", height=height,
                                selectmode="none")
            for c, text, w, anchor in cols:
                tree.heading(c, text=text, anchor=anchor)
                tree.column(c, width=px(w), anchor=anchor, stretch=(c in ("name", "account")))
            tree.tag_configure("alt", background=ROW_ALT)
            tree.tag_configure("good", foreground=GREEN)
            tree.tag_configure("warn", foreground=YELLOW)
            tree.tag_configure("idle", foreground=FG_DIM)
            sy = ttk.Scrollbar(card, orient="vertical", command=tree.yview)
            tree.configure(yscrollcommand=sy.set)
            tree.pack(side="left", fill="both", expand=True, padx=px(2), pady=px(2))
            sy.pack(side="right", fill="y")
            return tree

        # ---- Statistics tab
        sp = pages["stats"]
        stat_cards = card_grid(sp, [(k, label) for k, label, _ in self.STATS_LABELS], 4)
        stat_tree = table(sp, [("name", "Username", 150, "w"), ("session", "Session", 80, "center"),
                               ("play", "Today", 80, "center"), ("ok", "Rejoins", 70, "center"),
                               ("fail", "Failed", 65, "center"), ("uptime", "Uptime", 70, "center"),
                               ("last", "Last Disconnect", 150, "center"), ("longest", "Longest", 80, "center"),
                               ("rec", "Avg Recovery", 125, "center")])

        # ---- Monitor tab
        mp = pages["monitor"]
        mon_cards = card_grid(mp, [("clients", "Roblox Windows"), ("cpu", "CPU, All Clients"),
                                   ("mem", "Memory, All Clients"), ("commit", "Commit, All Clients"),
                                   ("gpu", "GPU, All Clients"), ("io", "Read + Write")],
                              3, spark=("cpu", "mem", "gpu", "io"))
        mon_cols = [("account", "Account", 150, "w"), ("state", "State", 90, "center"),
                    ("pid", "PID", 65, "center"), ("cpu", "CPU", 60, "e"), ("mem", "Memory", 80, "e"),
                    ("commit", "Commit", 80, "e"), ("gpu", "GPU", 55, "e"), ("vram", "GPU Mem", 80, "e"),
                    ("read", "Read", 85, "e"), ("write", "Write", 85, "e"), ("up", "Up", 70, "center")]
        mon_tree = table(mp, mon_cols, height=6)

        # ---- footer
        foot = ttk.Frame(body)
        foot.pack(fill="x", pady=(px(12), 0))
        ttk.Button(foot, text="Done", command=win.destroy).pack(side="right")

        def reset():
            if messagebox.askyesno(APP_TITLE, "Reset all statistics?\nThis can't be undone.", parent=win):
                self.stat_store.reset()
                self.in_game_since.clear()
                refresh_stats()

        reset_btn = ttk.Button(foot, text="Reset", command=reset, style="Danger.TButton")

        def spark(canvas, values, top=None):
            """A small line of recent values, scaled to the biggest one (or to top)."""
            canvas.delete("all")
            w, h = canvas.winfo_width(), canvas.winfo_height()
            if w < 10 or len(values) < 2:
                return
            hi = top or max(max(values), 1e-9)
            step = w / (ResourceMonitor.KEEP - 1)
            x0 = w - step * (len(values) - 1)
            pts = []
            for i, v in enumerate(values):
                pts += [x0 + i * step, h - 2 - (h - 4) * min(v / hi, 1)]
            canvas.create_line(0, h - 1, w, h - 1, fill=BORDER)
            canvas.create_line(*pts, fill=FG_DIM, width=max(1, px(1.5)), smooth=True)

        def refresh_stats():
            summary, per_account = self.stats_summary()
            for key, (text, sub) in summary.items():
                stat_cards[key][0].configure(text=text)
                if stat_cards[key][1] is not None:
                    stat_cards[key][1].configure(text=sub)
            stat_tree.delete(*stat_tree.get_children())
            for n, row in enumerate(per_account):
                tags = ["good" if row["in_game"] else "idle"] + (["alt"] if n % 2 else [])
                stat_tree.insert("", "end", tags=tags, values=tuple(row[c] for c in self.STATS_COLUMNS))

        def refresh_monitor():
            data = self.monitor_summary(monitor)
            if not data:
                return
            for key, (text, sub) in data["values"].items():
                value, sub_lbl, line = mon_cards[key]
                value.configure(text=text)
                if sub_lbl is not None:
                    sub_lbl.configure(text=sub)
                if line is not None:
                    spark(line, data["history"][key], top=100 if key in ("cpu", "gpu") else None)
            mon_tree.delete(*mon_tree.get_children())
            if not data["rows"]:
                mon_tree.insert("", "end", tags=["idle"], values=("No Roblox windows open",) + ("",) * 10)
            for i, (tag, values) in enumerate(data["rows"]):
                mon_tree.insert("", "end", tags=[tag] + (["alt"] if i % 2 else []), values=values)

        def refresh():
            if not win.winfo_exists():
                return
            refresh_stats()
            refresh_monitor()
            win.after(2000, refresh)

        show("monitor")
        refresh()
        win.after(700, refresh_monitor)  # first sample arrives just after opening
        win.bind("<Escape>", lambda e: win.destroy())
        win.update_idletasks()
        w, h = max(win.winfo_reqwidth(), px(980)), win.winfo_reqheight()
        x = self.winfo_rootx() + (self.winfo_width() - w) // 2
        y = self.winfo_rooty() + (self.winfo_height() - h) // 2
        win.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")
        win.deiconify()
        dark_titlebar(win)
        win.show_tab = show  # for tests

    def row_tags(self, a, index):
        tags = [status_tag(self.row_status(a))]
        if index % 2:
            tags.append("alt")
        return tags

    def refresh_tree(self):
        sel = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())
        for i, a in enumerate(self.snapshot_accounts()):
            self.tree.insert("", "end", iid=a["id"], values=self.row_values(a),
                             tags=self.row_tags(a, i))
        self.tree.selection_set([i for i in sel if self.tree.exists(i)])
        self.sync_dots()
        self.fit_game_column()
        self.fetch_game_names()

    def update_row(self, acc_id):
        if not self.tree.exists(acc_id):
            return
        for i, a in enumerate(self.snapshot_accounts()):
            if a["id"] == acc_id:
                self.tree.item(acc_id, values=self.row_values(a), tags=self.row_tags(a, i))
        self.fit_game_column()

    def select_all(self):
        """Select every account; if they're all selected already, deselect them all."""
        rows = self.tree.get_children()
        if rows and set(self.tree.selection()) == set(rows):
            self.tree.selection_remove(rows)
        else:
            self.tree.selection_set(rows)
        self.tree.focus_set()

    def selected(self, need_one=False):
        sel = list(self.tree.selection())
        if not sel:
            messagebox.showinfo(APP_TITLE, "Select an account first.", parent=self)
            return []
        if need_one and len(sel) > 1:
            sel = sel[:1]
        return sel

    def find(self, acc_id):
        for a in self.cfg["accounts"]:
            if a["id"] == acc_id:
                return a
        return None

    def persist(self):
        with self.lock:
            save_config(self.cfg)
        self.refresh_tree()

    # ---------------------------------------------------------------- actions
    def position_windows(self, save, remote=False):
        windows = game_windows()  # front to back
        live = {pid for _, pid in windows}
        owners = {}
        for account in self.snapshot_accounts():
            key = account["id"]
            pid = self.shown_pid(key)
            if pid not in live:
                pid = self.win_pid.get(key)
            if pid in live:
                # Skip ambiguous matches while the watcher catches up after a relaunch.
                owners[pid] = account if pid not in owners else None

        updates = {}
        targets = []
        for rank, (hwnd, pid) in enumerate(windows):
            account = owners.pop(pid, None)
            if not account:
                continue
            if save:
                pos = capture_position(hwnd, rank)
                if pos:
                    updates[account["id"]] = pos
            else:
                pos = saved_position(account)
                if pos:
                    targets.append((pos, hwnd))

        if save:
            count = len(updates)
            if count:
                try:
                    with self.lock:
                        accounts = [{**a, "position": updates[a["id"]]} if a["id"] in updates else a
                                    for a in self.cfg["accounts"]]
                        save_config({**self.cfg, "accounts": accounts})
                        for a in self.cfg["accounts"]:
                            if a["id"] in updates:
                                a["position"] = updates[a["id"]]
                except OSError as exc:
                    if remote:
                        return
                    messagebox.showerror("Positioning", f"Could not save positions. {exc}", parent=self)
                    return
        else:
            count = sum(deploy_position(hwnd, pos) for pos, hwnd in sorted(targets, reverse=True))

        action = "Saved" if save else "Deployed"
        self.write_log(f"Positioning - {action} {count} of {len(windows)} Roblox windows.")
        if not count and not remote:
            messagebox.showinfo("Positioning", "Wait for Roblox windows to appear in the account list."
                                + ("" if save else " Deploy requires previously saved positions."), parent=self)

    def show_add_menu(self):
        b = self.add_btn
        self.add_menu.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def add(self, prefill=None, acc_id=None):
        dlg = AccountDialog(self, prefill, title="Add account" if prefill else None)
        if dlg.result:
            with self.lock:
                self.cfg["accounts"].append({"id": acc_id or uuid.uuid4().hex[:8], **dlg.result})
            self.persist()
            self.write_log("Added.", dlg.result["name"])
            self.watcher.wake.set()  # show its dot right away
            return True
        return False

    def add_via_browser(self):
        """Log in on roblox.com in a fresh Chrome window; the account is picked up
        automatically once you're logged in."""
        acc_id = uuid.uuid4().hex[:8]  # the new account keeps this browser profile
        self.write_log("Opening the Roblox login page - log in there and the account "
                       "will be added. Close that window to cancel.")

        def worker():
            try:
                got = login_with_browser(acc_id, self.watcher.stop_evt)
            except Exception as e:
                got = None
                self.post("log", f"Couldn't open browser for login: {e}", None)
            self.post("browser_login", acc_id, got)

        threading.Thread(target=worker, daemon=True).start()

    def finish_browser_login(self, acc_id, got):
        if not got:
            remove_browser_profile(acc_id)
            self.write_log("Browser login cancelled (window closed before logging in).")
            return
        cookie, name = got
        if any(a["cookie"] == cookie or a["name"].lower() == name.lower()
               for a in self.snapshot_accounts()):
            if not messagebox.askyesno(APP_TITLE, f"{name} is already in the list. Add it again?",
                                       parent=self):
                remove_browser_profile(acc_id)
                return
        self.write_log("Logged in - pick its game and save.", name)
        self.deiconify()
        self.lift()
        if not self.add({"name": name, "cookie": cookie, "enabled": True}, acc_id):
            remove_browser_profile(acc_id)
            self.write_log("Not added (cancelled).", name)

    def edit(self, sel=None):
        sel = sel or self.selected(need_one=True)
        if not sel:
            return
        with self.lock:
            acc = dict(self.find(sel[0]))
        dlg = AccountDialog(self, acc)
        if not dlg.result:
            return
        with self.lock:
            current = self.find(sel[0])
            if current:  # it can be removed while the dialog is open
                current.update(dlg.result)
        if not current:
            return
        self.persist()
        self.watcher.wake.set()
        if self.engine and (acc["place_id"], acc["link_code"]) != (dlg.result["place_id"], dlg.result["link_code"]):
            self.write_log(f"[{dlg.result['name']}] New game saved. Click 'Launch Selected' to switch now.")

    def remove(self, sel=None):
        sel = sel or self.selected()
        if not sel:
            return
        if not messagebox.askyesno(APP_TITLE, f"Remove {len(sel)} account(s)? Their windows stay open.", parent=self):
            return
        with self.lock:
            self.cfg["accounts"] = [a for a in self.cfg["accounts"] if a["id"] not in sel]
        self.persist()
        for i in sel:  # their saved browser logins go too
            threading.Thread(target=remove_browser_profile, args=(i,), daemon=True).start()

    def open_browser(self, sel=None):
        """Open Chrome logged in as each selected account (like Account Manager)."""
        sel = sel or self.selected()
        if not sel:
            return
        with self.lock:
            accs = [dict(self.find(i)) for i in sel]

        def worker():
            for acc in accs:
                try:
                    open_browser_as(acc)
                    self.post("log", "Opened browser (don't press Log Out there - it would "
                                     "sign this account out of the rejoiner too).", acc["name"])
                except Exception as e:
                    self.post("log", f"Couldn't open browser: {e}", acc["name"])

        threading.Thread(target=worker, daemon=True).start()

    def toggle(self):
        sel = self.selected()
        if sel:
            self.toggle_ids(sel)

    def toggle_ids(self, sel):
        with self.lock:
            for i in sel:
                a = self.find(i)
                a["enabled"] = not a["enabled"]
                if a["enabled"]:
                    self.status_text.pop(i, None)
                else:
                    self.status_text[i] = "Disabled (window left open)"
        self.persist()

    def open_settings(self):
        """Small settings window behind the gear button."""
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        win = self.settings_win = tk.Toplevel(self)
        win.title("Settings")
        win.resizable(False, False)
        win.transient(self)
        dark_titlebar(win)
        body = ttk.Frame(win, padding=px(16))
        body.pack(fill="both", expand=True)

        def row(r, label, var, lo, hi, save):
            ttk.Label(body, text=label).grid(row=r, column=0, sticky="w", pady=(px(14) if r else 0, 0))
            sb = ttk.Spinbox(body, from_=lo, to=hi, width=6, textvariable=var, command=save)
            sb.grid(row=r, column=1, sticky="e", padx=(px(16), 0), pady=(px(14) if r else 0, 0))
            sb.bind("<FocusOut>", lambda e: save())
            sb.bind("<Return>", lambda e: save())

        row(0, "Check Interval (seconds)", self.interval, 5, 300, self.save_interval)
        row(1, "Launch Gap (seconds)", self.delay, MIN_LAUNCH_GAP, 120, self.save_delay)

        ttk.Label(body, text="Roblox Version").grid(row=2, column=0, sticky="w", pady=(px(14), 0))
        pick = ttk.Frame(body)
        pick.grid(row=2, column=1, sticky="e", padx=(px(16), 0), pady=(px(14), 0))
        self.version_picker(win, pick)

        def close():
            self.save_interval()
            self.save_delay()
            win.destroy()

        ttk.Label(body, text="Remote").grid(row=3, column=0, sticky="w", pady=(px(14), 0))
        links = ttk.Frame(body)
        links.grid(row=3, column=1, sticky="e", padx=(px(16), 0), pady=(px(14), 0))
        ttk.Button(links, text="Devices", command=self.remote_devices).pack(side="left", padx=(0, px(6)))
        ttk.Button(links, text="Pair Device", command=self.pair_device).pack(side="left")

        def check_row(r, text, is_on, flip):
            value = tk.BooleanVar(value=is_on())

            def clicked():
                flip()
                value.set(is_on())

            ttk.Checkbutton(body, text=text, variable=value, command=clicked).grid(
                row=r, column=0, columnspan=2, sticky="w", pady=(px(14), 0))

        check_row(4, "Start With Windows", startup_enabled, lambda: self.set_startup(not startup_enabled()))
        check_row(5, "Auto-Rejoin on Startup",
                  lambda: self.cfg["settings"].get("auto_start", False), self.flip_auto_start)

        ttk.Label(body, text="Close Settings").grid(row=6, column=0, sticky="w", pady=(px(14), 0))
        close_options = ttk.Frame(body)
        close_options.grid(row=6, column=1, sticky="e", padx=(px(16), 0), pady=(px(14), 0))
        to_tray = tk.BooleanVar(value=bool(self.cfg["settings"].get("close_to_tray")))
        for text, value in (("Minimize to Tray", True), ("Exit App", False)):
            ttk.Radiobutton(close_options, text=text, variable=to_tray, value=value,
                            command=lambda: self.set_close_to_tray(to_tray.get())).pack(side="left", padx=(px(6), 0))

        ttk.Label(body, text="Setup Wizard").grid(row=7, column=0, sticky="w", pady=(px(14), 0))
        ttk.Button(body, text="Run Again", command=lambda: (close(), self.open_wizard())).grid(
            row=7, column=1, sticky="e", padx=(px(16), 0), pady=(px(14), 0))

        ttk.Button(body, text="Done", command=close).grid(row=8, column=0, columnspan=2,
                                                          sticky="e", pady=(px(16), 0))
        win.protocol("WM_DELETE_WINDOW", close)
        win.bind("<Escape>", lambda e: close())
        win.update_idletasks()  # open it near the gear (bottom right of the app)
        x = self.winfo_rootx() + self.winfo_width() - win.winfo_reqwidth() - px(20)
        y = self.winfo_rooty() + self.winfo_height() - win.winfo_reqheight() - px(60)
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    def version_picker(self, win, pick):
        settings = self.cfg["settings"]
        choice = tk.StringVar(win, settings["roblox_version"])
        hint = tk.StringVar(win)

        def refresh():
            choice.set(settings["roblox_version"])
            if choice.get() == "current":
                hint.set("Pinned to " + settings["roblox_current_build"])
                return
            path = Path(settings.get("roblox_player_path") or "")
            hint.set(f"{path.parent.name}/{path.name}" if choice.get() == "custom" else "")

        def save(mode, path=None):
            with self.lock:
                updated = dict(settings, roblox_version=mode)
                if mode == "current":
                    updated["roblox_current_build"] = path
                elif path:
                    updated["roblox_player_path"] = str(path)
                try:
                    save_config(dict(self.cfg, settings=updated))
                except OSError:
                    return False
                settings.update(updated)
            self._player_error = None
            return True

        def select(mode, path=None):
            saved = save(mode, path)
            refresh()
            if not saved:
                messagebox.showerror("Roblox Version", "Could not save the selected version.", parent=win)

        def browse():
            refresh()  # Keep the saved choice until validation succeeds.
            old = settings.get("roblox_player_path")
            initial = Path(old).parent if old else ROBLOX_VERSIONS_DIR
            filename = filedialog.askopenfilename(parent=win, title="Choose Roblox game client",
                initialdir=str(initial) if initial.is_dir() else None,
                filetypes=[("Roblox game client", "*.exe")])
            if not filename:
                return
            check("custom", filename)

        def check(mode, filename=None):
            refresh()
            current.state(["disabled"])
            latest.state(["disabled"])
            custom.state(["disabled"])
            hint.set("Checking Roblox player…")
            result = queue.Queue()

            def verify():
                try:
                    result.put(pin_current_player() if mode == "current" else
                               custom_player({"roblox_version": "custom", "roblox_player_path": filename}))
                except PlayerError as exc:
                    result.put(exc)

            def finish():
                try:
                    value = result.get_nowait()
                except queue.Empty:
                    win.after(50, finish)
                    return
                current.state(["!disabled"])
                latest.state(["!disabled"])
                custom.state(["!disabled"])
                if isinstance(value, PlayerError):
                    refresh()
                    messagebox.showerror("Roblox Version", str(value), parent=win)
                else:
                    select(mode, value)

            threading.Thread(target=verify, daemon=True).start()
            win.after(50, finish)

        current = ttk.Radiobutton(pick, text="Current", variable=choice, value="current",
                                  command=lambda: check("current"))
        latest = ttk.Radiobutton(pick, text="Latest", variable=choice, value="newest",
                                 command=lambda: select("newest"))
        custom = ttk.Radiobutton(pick, text="Custom", variable=choice, value="custom", command=browse)
        current.grid(row=0, column=0)
        latest.grid(row=0, column=1, padx=(px(10), 0))
        custom.grid(row=0, column=2, padx=(px(10), 0))
        ttk.Label(pick, textvariable=hint, style="Section.TLabel", wraplength=px(240),
                  justify="right").grid(row=1, column=0, columnspan=3, sticky="e")
        self.refresh_version_picker = refresh
        refresh()

    def watch_client_changes(self):
        monitor = ClientChanges(LOG_DIR, ROBLOX_VERSIONS_DIR)
        stop = self.watcher.stop_evt
        while not stop.is_set():
            try:
                changes = monitor.scan(self.get_settings())
                if changes:
                    self.post("client_change", None, *changes)
            except OSError:
                pass  # Installer may temporarily lock the directories.
            stop.wait(1)

    def watch_roblox_updates(self):
        """Post Roblox version changes independently of the selected player."""
        stop = self.watcher.stop_evt
        last = None
        while not stop.is_set():
            started = time.monotonic()
            discord = self.cfg["discord"]
            enabled = discord["webhook"] and discord["events"].get("roblox_update")
            live = live_roblox_version(VERSION_POLL_SECONDS if enabled else 600)
            if live:
                version = live[1] or live[0]
                if version and live != last:
                    self.post("roblox_version", version, live[0])
                    last = live
            stop.wait(max(0, started + VERSION_POLL_SECONDS - time.monotonic()))

    def save_delay(self):
        try:
            v = max(MIN_LAUNCH_GAP, min(120, int(self.delay.get())))
        except (tk.TclError, ValueError):
            return
        with self.lock:
            self.cfg["settings"]["seconds_between_launches"] = v
        self.persist()

    def save_interval(self):
        try:
            v = max(5, min(300, int(self.interval.get())))
        except (tk.TclError, ValueError):
            return
        with self.lock:
            self.cfg["settings"]["check_interval_sec"] = v
        self.persist()

    def retry_multi_instance(self):
        if self.closing_players:
            return
        if not grab_singleton_mutex():
            self.after(1000, self.retry_multi_instance)
        elif not self.engine:
            self.bar.configure(text="Idle")

    def launch_ready(self, remote=False):
        if self.closing_players:
            return False
        if grab_singleton_mutex():
            if not self.engine:
                self.bar.configure(text="Idle")
            return True
        self.bar.configure(text="Multi-instance unavailable. Close Roblox before launching.")
        if remote:  # nobody may be at the PC to answer a pop-up
            self.write_log("Couldn't launch: multi-instance mode is unavailable. Close Roblox first.", level="error")
            return False
        messagebox.showwarning(APP_TITLE, "Multi-instance mode is unavailable. Starting now could "
                               "replace an open Roblox window.\n\nClose Roblox, or use Select All "
                               "and Kill All Instances. Then press Start again.", parent=self)
        return False

    def start(self, remote=False):
        if not any(a["enabled"] for a in self.snapshot_accounts()):
            messagebox.showinfo(APP_TITLE, "Add at least one enabled account first.", parent=self)
            return
        if getattr(self, "oneshot", None) and self.oneshot.is_alive():
            messagebox.showinfo(APP_TITLE, "Still rejoining the selected accounts - press start "
                                           "again once that's done.", parent=self)
            return
        if not self.launch_ready(remote=remote):
            return
        self._player_error = None
        self.engine = Engine(self, auto=True)
        self.engine.start()
        self.session_started = time.time()
        self.set_running(True)

    def update_kill_label(self, _e=None):
        """Kill / Kill (2) / Kill all, depending on what's selected."""
        rows, sel = self.tree.get_children(), self.tree.selection()
        if sel and set(sel) == set(rows):
            text = "Kill All Instances"
        elif len(sel) <= 1:
            text = "Kill Instance"
        else:
            text = f"Kill Instances ({len(sel)})"
        if self.kill_btn.cget("text") != text:
            self.kill_btn.configure(text=text)

    def kill_selected(self):
        """Close the selected accounts' Roblox windows. With every account selected,
        close every Roblox window (tray processes too), like before."""
        rows, sel = self.tree.get_children(), list(self.tree.selection())
        if not sel:
            messagebox.showinfo(APP_TITLE, "Select the accounts to kill first.\n\n"
                                           "Select all, then kill, closes every Roblox window.", parent=self)
            return
        if set(sel) == set(rows):
            self.kill_all()
            return
        self.kill_instances(sel)

    def kill_instances(self, sel, remote=False):
        targets = []
        for i in sel:
            a = self.find(i)
            pid = self.pids.get(i) or self.win_pid.get(i)
            if a and pid and psutil.pid_exists(pid):
                targets.append((a, pid))
        if not targets:
            self.write_log("None of the selected accounts have a Roblox window open.", level="warning")
            return
        names = ", ".join(self.shown_name(a["name"]) for a, _ in targets)
        msg = f"Close the Roblox window of {len(targets)} account(s)?\n\n{names}"
        if self.engine:
            msg += "\n\nThey'll be disabled too, or auto-rejoin would just open them again."
        if not remote and not messagebox.askyesno(APP_TITLE, msg, parent=self):
            return
        if self.engine:
            on = [a["id"] for a, _ in targets if a["enabled"]]
            if on:
                self.toggle_ids(on)
            for a, _ in targets:
                self.engine.command("close", a["id"])
        for a, pid in targets:
            kill(pid)
            self.write_log("Killed its Roblox window" + (" (and disabled it)." if self.engine else "."),
                           a["name"], "warning")

    def kill_all(self):
        """All accounts selected means every Player, including untracked windows."""
        if self.closing_players:
            return
        if messagebox.askyesno(APP_TITLE, "Close every Roblox Player on this PC, including "
                               "untracked windows and background players?\n\n"
                               "This also stops auto-rejoin and pending launches.", parent=self):
            self.close_all_now()

    def close_all_now(self):
        if self.closing_players:
            return
        self.closing_players = True
        self.kill_btn.state(["disabled"])
        if self.engine:
            self.stop()
        if getattr(self, "oneshot_stop", None):
            self.oneshot_stop.set()
        if self.auto_start_timer is not None:
            self.after_cancel(self.auto_start_timer)
            self.auto_start_timer = None
        self.bar.configure(text="Closing Roblox players…")

        def worker():
            try:
                self.post("players_closed", *close_players())
            except Exception:
                self.post("players_closed", 0, None)

        threading.Thread(target=worker, daemon=True).start()

    def players_closed(self, closed, remaining):
        self.closing_players = False
        self.kill_btn.state(["!disabled"])
        self.watcher.wake.set()
        self.watcher.network_wake.set()
        if remaining is None or remaining:
            msg = ("Could not check all Roblox processes." if remaining is None else
                   f"{remaining} Roblox Player process(es) are still running.")
            self.bar.configure(text=msg)
            messagebox.showwarning(APP_TITLE, msg + " Check Task Manager before trying again.", parent=self)
            return
        self.write_log(f"Closed {closed} Roblox Player process(es).")
        self.bar.configure(text="Idle")
        self.launch_ready()

    def stop(self):
        if self.engine:
            self.engine.stop_evt.set()
            self.engine.wake.set()
            self.write_log("Stopping... (finishes the current launch first)")
            self.stop_btn.configure(state="disabled")

    def reset_statuses(self):
        """Auto-rejoin is off: nothing is being watched, so every account shows Idle
        (or Disabled) with no PID, instead of whatever it said last."""
        self.status_text.clear()
        self.pids.clear()
        self.refresh_tree()

    def set_running(self, running):
        self.start_btn.configure(state="disabled" if running else "normal")
        self.stop_btn.configure(state="normal" if running else "disabled")
        if running:
            self.bar.configure(fg=FG, text="Live")
            self.pulse()
        else:
            self.bar.configure(fg=FG_DIM, text="Idle")
            self.dot.configure(fg=FG_DIM)
            self.session_started = None
            self.down_since.clear()  # nothing will rejoin them now

    def rejoin_selected(self):
        sel = self.selected()
        if sel:
            self.rejoin_ids(sel)

    def rejoin_ids(self, sel, remote=False, anyway=False):
        """anyway: launch even if the build check fails (the user chose to)."""
        if not self.launch_ready(remote=remote):
            return
        self._player_error = None
        if self.engine:  # auto-rejoin is on: let it do it, so it keeps watching them
            for i in sel:
                self.engine.command("rejoin", i)
            self.write_log(f"Rejoin queued for {len(sel)} account(s).")
            return
        # auto-rejoin is off: just launch the selected games, nothing else is turned on
        if getattr(self, "oneshot", None) and self.oneshot.is_alive():
            self.write_log("Still launching the last batch - wait for it to finish.")
            return
        with self.lock:
            accs = [dict(self.find(i)) for i in sel]
        settings = self.get_settings()
        gap = settings["seconds_between_launches"]
        self.write_log(f"Launching {len(accs)} selected account(s).")

        stop = self.oneshot_stop = threading.Event()

        def worker():
            batch = Engine(self)
            batch.launch_anyway = anyway
            skipped = []
            try:
                launch_all(batch, skipped)
            finally:
                if skipped and not stop.is_set():
                    self.post("launch_skipped", skipped)

        def launch_all(batch, skipped):
            for n, acc in enumerate(accs):
                if stop.is_set():
                    return
                started = time.time()
                try:
                    note = quick_launch(acc, settings, stop, self, worker=batch)
                    if stop.is_set():
                        return
                    self.post("log", f"Launched {note}." if note else "Launched.", acc["name"])
                except PlayerError as exc:
                    if not stop.is_set():
                        self.post("client_change", acc["name"], str(exc))
                    if isinstance(exc, UnsafeRejoin) and not isinstance(exc, InstallerConflict):
                        skipped.append((acc["id"], acc["name"], str(exc)))  # nothing was launched: do the others
                        continue
                    self.post("player_error", str(exc))
                    return
                except Exception as e:
                    self.post("log", f"Couldn't launch: {e}", acc["name"])
                if n < len(accs) - 1 and stop.wait(max(0, gap - (time.time() - started))):
                    return

        self.oneshot = threading.Thread(target=worker, daemon=True)
        self.oneshot.start()

    def launch_skipped(self, skipped):
        if messagebox.askanyway(
                "Roblox Version", f"Skipped {len(skipped)} account(s) to protect your open games:\n\n"
                + "\n\n".join(f"{self.shown_name(name)}: {why}" for _, name, why in skipped)
                + "\n\nLaunching anyway could make Roblox update and close your open games.",
                action="Launch Anyway", parent=self):
            self.rejoin_ids([acc_id for acc_id, _, _ in skipped], anyway=True)

    # ------------------------------------------------------- product features
    def open_wizard(self):
        if self.wizard and self.wizard.winfo_exists():
            self.wizard.lift()
            return
        self.wizard = OnboardingWizard(self)

    def set_startup(self, on):
        try:
            set_startup(on)
            self.write_log("NeverIdle will start with Windows." if on else "NeverIdle won't start with Windows.")
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"Couldn't change the startup setting:\n{e}", parent=self)

    def flip_auto_start(self):
        with self.lock:
            on = self.cfg["settings"]["auto_start"] = not self.cfg["settings"].get("auto_start", False)
        self.persist()
        self.write_log("Auto-rejoin will start by itself when NeverIdle opens." if on
                       else "Auto-rejoin won't start by itself anymore.")

    def set_phone_view(self, on):
        with self.lock:
            self.cfg["web"]["enabled"] = on
        self.persist()
        if on and not self.web:
            self.start_web()
        elif not on and self.web:
            self.web.stop()
            self.web = None
            self.write_log("Remote is off.")

    def auto_start(self):
        self.auto_start_timer = None
        if not self.engine:
            self.write_log("Starting auto-rejoin (Start Rejoining When NeverIdle Opens is on).")
            self.start()

    def check_for_update(self):
        """Look for a newer release on GitHub (once per launch, in the background)."""
        def worker():
            try:
                r = requests.get(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
                                 headers={"Accept": "application/vnd.github+json"}, timeout=8)
                if r.ok:
                    d = r.json()
                    tag = (d.get("tag_name") or "").lstrip("vV")
                    if tag and version_tuple(tag) > version_tuple(APP_VERSION):
                        self.post("update", tag, d)
            except Exception:
                pass  # offline or rate-limited: try again next launch
        threading.Thread(target=worker, daemon=True).start()

    def show_update(self, tag, release):
        self.write_log(f"NeverIdle {tag} is out (you have {APP_VERSION}). Click Update in the bottom "
                       "right to download it.", level="info")
        ttk.Button(self.foot, text=f"Update to v{tag}", style="Accent.TButton", cursor="hand2",
                   command=lambda: self.confirm_update(tag, release)).pack(side="right", padx=(0, px(8)), before=self.notice)

    def confirm_update(self, tag, release):
        message = f"Install NeverIdle v{tag}?"
        details = "\nNeverIdle will restart after installation.\nRoblox windows will stay open."
        win, buttons, icon, label = messagebox.layout(self, "Update NeverIdle", message + details, "question")
        self.update_win = win

        def worker():
            folder = None
            try:
                folder = Path(tempfile.mkdtemp(prefix="NeverIdle-"))
                setup = download_update(tag, release, folder, lambda n: self.post("update_progress", n))
                start_update(setup)
            except Exception as exc:
                if folder:
                    shutil.rmtree(folder, ignore_errors=True)
                self.post("update_failed", str(exc))
                return
            self.post("update_ready")

        def install():
            win.unbind("<Return>")
            win.unbind("<Escape>")
            win.protocol("WM_DELETE_WINDOW", lambda: None)
            win.geometry(f"{win.winfo_width()}x{win.winfo_height()}")
            icon.configure(text="↓")
            label.configure(text=f"Updating NeverIdle to v{tag}" + details)
            buttons.grid_configure(sticky="ew")
            buttons.configure(height=buttons.winfo_height())
            buttons.pack_propagate(False)
            for button in buttons.winfo_children():
                button.destroy()
            ttk.Label(buttons, text="Downloading").pack(side="left")
            self.update_status = ttk.Label(buttons, text="0%", width=9, anchor="e", foreground=FG_DIM)
            self.update_status.pack(side="right")
            self.update_progress = ttk.Progressbar(buttons, style="Update.Horizontal.TProgressbar", length=px(80))
            self.update_progress.pack(side="left", fill="x", expand=True, padx=(px(10), 0))
            threading.Thread(target=worker, daemon=True).start()

        first = ttk.Button(buttons, text="Install now", style="Accent.TButton", command=install)
        first.pack(side="left", padx=(px(8), 0))
        cancel = ttk.Button(buttons, text="Cancel", command=win.destroy)
        cancel.pack(side="left", padx=(px(8), 0))
        win.bind("<Escape>", lambda e: win.destroy())
        win.bind("<Return>", lambda e: cancel.invoke() if win.focus_get() == cancel else first.invoke())
        messagebox.present(win, self, first)

    # --------------------------------------------------------- remote control
    def web_command(self, cmd, acc_id, who="Remote", options=None, device_id=None):
        """Run validated commands on the desktop after checking for revocation."""
        device = self.web.device(device_id) if self.web else None
        if not device or device.get("role") != "control":
            return
        if cmd in WebView.SELECTION:
            ids = acc_id
            if not all(self.find(i) for i in ids):
                return
            if cmd == "order":
                if set(ids) == set(self.tree.get_children()):
                    for n, row in enumerate(ids):
                        self.tree.move(row, "", n)
                    self.save_order()
            elif cmd == "edit_pc":
                self.deiconify()
                self.lift()
                self.edit(ids)
            elif cmd == "launch_selected":
                self.rejoin_ids(ids, remote=True)
            elif cmd == "toggle_selected":
                self.toggle_ids(ids)
            elif cmd == "kill_selected":
                self.kill_instances(ids, remote=True)
            elif cmd == "edit":
                with self.lock:
                    self.find(ids[0]).update(fullscreen=options["maximized"], fps_cap=options["fps"])
                self.persist()
            elif cmd == "browser":
                self.open_browser(ids)
            elif cmd == "remove":
                self.remove(ids)
            return
        if cmd in ("save_positions", "deploy_positions"):
            return self.position_windows(cmd == "save_positions", remote=True)
        if cmd == "hide_names":
            return self.flip_hide()
        if cmd == "preferences":
            self.interval.set(options["interval"])
            self.delay.set(options["gap"])
            with self.lock:
                self.cfg["settings"].update(check_interval_sec=options["interval"],
                                            seconds_between_launches=options["gap"],
                                            roblox_version=options["version"],
                                            auto_start=options["auto"], close_to_tray=options["tray"])
            self.persist()
            self._player_error = None
            if self.settings_win and self.settings_win.winfo_exists():
                self.refresh_version_picker()
            return
        if cmd == "alerts":
            with self.lock:
                self.cfg["discord"]["events"].update(options)
            self.persist()
            return
        if cmd in ("add", "login", "settings", "discord"):
            self.deiconify()
            self.lift()
            return {"add": self.add, "login": self.add_via_browser,
                    "settings": self.open_settings, "discord": self.open_discord}[cmd]()
        a = self.find(acc_id) if acc_id else None
        name = a["name"] if a else None
        if cmd == "start":
            if self.engine:
                return
            if not any(x["enabled"] for x in self.snapshot_accounts()):
                self.write_log(f"{who}: can't start - no enabled accounts.", level="warning")
                return
            if getattr(self, "oneshot", None) and self.oneshot.is_alive():
                self.write_log(f"{who}: can't start yet - still launching the last batch.", level="warning")
                return
            self.write_log(f"Start pressed on {who}.")
            self.start(remote=True)
        elif cmd == "stop":
            if self.engine:
                self.write_log(f"Stop pressed on {who}.")
                self.stop()
        elif cmd == "rejoin_all":
            ids = [x["id"] for x in self.snapshot_accounts() if x["enabled"]]
            if ids:
                self.write_log(f"Rejoin all pressed on {who}.")
                self.rejoin_ids(ids, remote=True)
        elif cmd == "close_all":
            self.write_log(f"Close all pressed on {who}.", level="warning")
            self.close_all_now()
        elif not a:
            return
        elif cmd == "rejoin":
            if not a["enabled"]:
                self.write_log(f"{who}: it's disabled - turn it on first.", name, "warning")
                return
            self.write_log(f"Rejoin requested from {who}.", name)
            self.rejoin_ids([acc_id], remote=True)
        elif cmd == "toggle":
            self.write_log(("Disabled" if a["enabled"] else "Enabled") + f" from {who}.", name)
            self.toggle_ids([acc_id])
        elif cmd == "close":
            # disable it too, or auto-rejoin would just open it again
            if a["enabled"]:
                self.toggle_ids([acc_id])
            pid = self.pids.get(acc_id) or self.win_pid.get(acc_id)
            if self.engine:
                self.engine.command("close", acc_id)
            if pid:
                kill(pid)
            self.write_log(f"Closed from {who} (and disabled, so it stays closed).", name, "warning")

    # ------------------------------------------------------------------ remote
    def start_web(self):
        w = self.cfg["web"]
        if self.web or not w.get("enabled", False):
            return
        try:
            self.web = WebView(self, w.get("relay") or REMOTE_RELAY, w["token"])
        except ValueError as exc:
            self.write_log(str(exc), level="error")
            return
        except ImportError:
            self.write_log("Remote needs the cryptography package: pip install cryptography", level="error")
            return
        self.web.start()

    def remote_parent(self):
        return self.settings_win if self.settings_win and self.settings_win.winfo_exists() else self

    def ensure_remote(self):
        """Turn Remote on if it's off (asks first). True if it's running."""
        if self.web:
            return True
        if self.cfg["web"].get("enabled"):
            messagebox.showinfo(APP_TITLE, "Remote couldn't start. Check your connection and try again.",
                                parent=self.remote_parent())
            return False
        if not messagebox.askyesno(APP_TITLE, "Turn on Remote?\n\nPaired phones can see account names, "
                                              "statuses and statistics and control NeverIdle from anywhere. "
                                              "Everything is end-to-end encrypted.",
                                   parent=self.remote_parent()):
            return False
        with self.lock:
            self.cfg["web"]["enabled"] = True
            save_config(self.cfg)
        self.start_web()
        return bool(self.web)

    def centre_on(self, win, parent):
        win.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - win.winfo_reqwidth()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - win.winfo_reqheight()) // 2
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    # -------------------------------------------------------------- pairing
    def open_remote_page(self):
        # Fragments stay in the browser, outside the HTTP request.
        import webbrowser
        if not self.web:
            return
        relay = relay_origin(self.cfg["web"].get("relay") or REMOTE_RELAY)
        webbrowser.open(relay + "/#pc=" + quote(socket.gethostname(), safe=""))

    def pair_device(self):
        """Settings → Remote → Pair Device: a QR code and an 8-character code (120 s) for
        the Remote page; new devices get Control."""
        if not self.ensure_remote():
            return
        old = getattr(self, "pair_win", None)
        if old and old.winfo_exists():
            old.destroy()
        parent = self.remote_parent()
        win = self.pair_win = tk.Toplevel(parent)
        win.title("Pair a Device")
        win.resizable(False, False)
        win.transient(parent)
        dark_titlebar(win)
        body = ttk.Frame(win, padding=px(18))
        body.pack(fill="both", expand=True)
        relay = relay_origin(self.cfg["web"].get("relay") or REMOTE_RELAY)
        ttk.Label(body, text="Pair only trusted devices. Pairing grants Control.", font=(FONT, 11)).pack()
        win.qr = tk.Label(body, bd=0, bg=BG)
        win.qr.pack(pady=(px(10), px(10)))
        line = tk.Frame(body, bg=BG)
        line.pack()
        tk.Label(line, text="or open ", font=(FONT, 9), bg=BG, fg=FG_DIM).pack(side="left")
        link = tk.Label(line, text=relay.split("://")[-1], font=(FONT, 9, "underline"), bg=BG,
                        fg="#4ca0e8", cursor="hand2")
        link.pack(side="left")
        link.bind("<Button-1>", lambda e: self.open_remote_page())
        tk.Label(line, text=" and enter:", font=(FONT, 9), bg=BG, fg=FG_DIM).pack(side="left")
        win.code = tk.Label(body, font=(FONT, 26), bg=BG, fg=FG, cursor="hand2")
        win.code.pack(pady=(px(4), 0))
        copy_btn = ttk.Button(body, text="Copy Code")
        copy_btn.pack(pady=(px(2), px(4)))

        def copy_code(_e=None):
            self.clipboard_clear()
            self.clipboard_append(win.code.cget("text"))
            copy_btn.configure(text="Copied ✓")
            win.after(1500, lambda: copy_btn.winfo_exists() and copy_btn.configure(text="Copy Code"))

        copy_btn.configure(command=copy_code)
        win.code.bind("<Button-1>", copy_code)
        win.timer = ttk.Label(body, foreground=FG_DIM, font=(FONT, 8))
        win.timer.pack()
        win.status = tk.Label(body, font=(FONT, 10), bg=BG, fg=FG, wraplength=px(380), justify="center")
        win.status.pack(pady=(px(14), 0))
        ttk.Label(body, text="Keep this code private. Remove paired devices in Remote settings to revoke access.",
                             foreground=FG_DIM, font=(FONT, 8),
                  wraplength=px(380), justify="center").pack(side="bottom", pady=(px(14), 0))

        def close():
            if self.web:
                self.web.close_pairing()
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", close)
        win.bind("<Escape>", lambda e: close())
        self.show_pair_code(self.web.open_pairing())
        self.centre_on(win, parent)
        win.grab_set()

    def show_pair_code(self, code):
        win = getattr(self, "pair_win", None)
        if not (win and win.winfo_exists()):
            return
        relay = relay_origin(self.cfg["web"].get("relay") or REMOTE_RELAY)
        win.code.configure(text=f"{code[:4]}-{code[4:]}")
        win.until = time.time() + PAIR_SECONDS
        win.status.configure(text="Waiting for your phone…", fg=FG)
        try:
            import qrcode  # pip install qrcode (optional: without it there's just the code)
            from PIL import ImageTk
            qr = qrcode.QRCode(border=2, box_size=max(4, px(5)))
            qr.add_data(f"{relay}/#pair={code}")
            img = qr.make_image(fill_color="black", back_color="white").get_image().convert("RGB")
            win.qr_img = ImageTk.PhotoImage(img)  # keep a reference, or Tk shows nothing
            win.qr.configure(image=win.qr_img)
        except Exception:
            win.qr.pack_forget()

        def countdown():
            if not win.winfo_exists() or win.code.cget("text") != f"{code[:4]}-{code[4:]}":
                return
            left = int(win.until - time.time())
            if self.web and self.web.pairing and self.web.pairing["stage"] != "open":
                win.timer.configure(text="")
                if left > 0:
                    win.after(1000, countdown)
                    return
            if left <= 0:
                if self.web:
                    self.web.close_pairing()
                win.timer.configure(text="")
                win.status.configure(text="The code ran out.", fg=FG_DIM)
                ttk.Button(win.status.master, text="New Code",
                           command=lambda: (win.destroy(), self.pair_device())).pack(pady=(px(10), 0))
                return
            if self.web and not self.web.connected:
                win.timer.configure(text="Connecting to the Remote server… (can take a minute)")
            else:
                win.timer.configure(text=f"Code works for {left} s")
            win.after(1000, countdown)

        countdown()

    def on_remote_pair(self, kind, *args):
        """Pairing news from the Remote thread (always handled on the Tk thread)."""
        win = getattr(self, "pair_win", None)
        if not (win and win.winfo_exists()):
            return
        if kind == "code":
            self.show_pair_code(args[0])
        elif kind == "joined":
            win.status.configure(text="A device entered the code. Making a secure link…", fg=FG)
        elif kind == "failed":
            win.status.configure(text=args[0], fg="#ff6b6b")
        elif kind == "verified" and self.web:
            dev = self.web.finish_pairing(args[0])
            if dev:
                self.write_log(f"Paired “{dev['name']}” with Remote (Control).", level="success")
                win.destroy()
                devs = getattr(self, "devices_win", None)
                if devs and devs.winfo_exists():
                    devs.refresh()

    # -------------------------------------------------------------- devices
    def remote_devices(self):
        """Settings → Remote → Devices: every paired device, its role, and Revoke."""
        old = getattr(self, "devices_win", None)
        if old and old.winfo_exists():
            old.lift()
            return
        parent = self.remote_parent()
        win = self.devices_win = tk.Toplevel(parent)
        win.title("Remote Devices")
        win.resizable(False, False)
        win.transient(parent)
        dark_titlebar(win)
        body = ttk.Frame(win, padding=px(16))
        body.pack(fill="both", expand=True)

        def grant_control(dev_id):
            with self.lock:
                for device in self.cfg["web"]["devices"]:
                    if device["id"] == dev_id:
                        device["role"] = "control"
                        break
            self.persist()
            refresh()

        def revoke(dev_id, name):
            with self.lock:
                self.cfg["web"]["devices"] = [d for d in self.cfg["web"]["devices"] if d["id"] != dev_id]
            self.persist()
            self.write_log(f"Remote: removed “{name}”.", level="warning")
            refresh()

        def flip_remote():
            self.set_phone_view(not self.cfg["web"].get("enabled"))
            refresh()

        def refresh():
            for w in body.winfo_children():
                w.destroy()
            on = bool(self.web)
            top = ttk.Frame(body)
            top.grid(row=0, column=0, columnspan=4, sticky="we")
            ttk.Label(top, text="Remote is " + ("on" if on else "off"),
                      font=(FONT, 11)).pack(side="left")
            ttk.Button(top, text="Pair Device", style="Accent.TButton",
                       command=self.pair_device).pack(side="right")
            ttk.Button(top, text="Turn Off" if on else "Turn On",
                       command=flip_remote).pack(side="right", padx=(0, px(6)))
            devices = [dict(d) for d in self.cfg["web"]["devices"]]
            if not devices:
                ttk.Label(body, text="No devices yet. Click Pair Device, then scan the QR code with your phone.",
                          foreground=FG_DIM).grid(row=1, column=0, columnspan=4, sticky="w", pady=(px(16), 0))
            for i, d in enumerate(devices, start=1):
                seen = self.web.last_seen.get(d["id"]) if self.web else None
                when = time.strftime("%d %b %Y", time.localtime(d["added"])) if d["added"] else "?"
                info = f"Paired {when}" + (f" · used {fmt_dur(time.time() - seen)} ago" if seen else "")
                cell = ttk.Frame(body)
                cell.grid(row=i, column=0, sticky="w", pady=(px(14), 0))
                # the name opens the Remote page (on a paired browser it goes straight to the dashboard)
                name = tk.Label(cell, text=d["name"], font=(FONT, 10, "underline"), bg=BG,
                                fg="#4ca0e8", cursor="hand2")
                name.pack(anchor="w")
                name.bind("<Button-1>", lambda e: self.open_remote_page())
                ttk.Label(cell, text=info, foreground=FG_DIM, font=(FONT, 8)).pack(anchor="w")
                if d["role"] != "control":
                    access = ttk.Button(body, text="Grant Control", command=lambda i=d["id"]: grant_control(i))
                    access.grid(row=i, column=1, columnspan=2, padx=(px(14), 0), pady=(px(14), 0))
                ttk.Button(body, text="Remove", style="Danger.TButton",
                           command=lambda i=d["id"], n=d["name"]: revoke(i, n)).grid(
                    row=i, column=3, padx=(px(14), 0), pady=(px(14), 0))
            ttk.Label(body, text="New devices get Control automatically. Remove a device to revoke access.",
                      foreground=FG_DIM, font=(FONT, 8), wraplength=px(480), justify="left").grid(
                row=len(devices) + 2, column=0, columnspan=4, sticky="w", pady=(px(16), 0))
            ttk.Button(body, text="Done", command=win.destroy).grid(
                row=len(devices) + 3, column=0, columnspan=4, sticky="e", pady=(px(12), 0))

        win.refresh = refresh
        refresh()
        win.bind("<Escape>", lambda e: win.destroy())
        self.centre_on(win, parent)

    def restore_window_geometry(self):
        """Put the window back where it was at the last close, if that spot is still on a
        screen (a monitor may have been unplugged since); else keep the default size."""
        geom = self.cfg["window"].get("geometry")
        m = re.fullmatch(r"(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)", str(geom or ""))
        if not m:
            return
        w, h = max(int(m[1]), px(800)), max(int(m[2]), px(460))
        x, y = int(m[3].replace("+-", "-").lstrip("+")), int(m[4].replace("+-", "-").lstrip("+"))
        # the title bar must land on a monitor's work area, or the window can't be dragged back
        rect = _RECT(x, y, x + w, y + px(30))
        try:
            on_screen = ctypes.windll.user32.MonitorFromRect(ctypes.byref(rect), 0)  # 0 = DEFAULTTONULL
        except (AttributeError, OSError):
            on_screen = True
        if on_screen:
            self.geometry(f"{w}x{h}+{x}+{y}")  # "+-8" = 8px left of the screen edge
            self._normal_geom = f"{w}x{h}+{x}+{y}"
        else:
            self.geometry(f"{w}x{h}")

    def _track_geometry(self, e):
        if e.widget is self and self.state() == "normal":
            self._normal_geom = self.wm_geometry()

    def save_window_geometry(self):
        state = self.state()
        if state == "normal":
            self._normal_geom = self.wm_geometry()
        win = dict(self.cfg.get("window") or {})
        if self._normal_geom:
            win["geometry"] = self._normal_geom
        if state in ("normal", "zoomed"):  # minimized: keep what it was before
            win["zoomed"] = state == "zoomed"
        with self.lock:
            self.cfg["window"] = win
            save_config(self.cfg)

    def on_close(self):
        """The window's X: hide in the tray or quit, as set in Settings."""
        if self.cfg["settings"].get("close_to_tray"):
            self.hide_to_tray()
        else:
            self.quit_app()

    def hide_to_tray(self, quiet=False):
        """Hide the window; NeverIdle keeps running behind its tray icon."""
        try:
            self.save_window_geometry()
        except Exception:
            pass
        self.tray.show()
        self.withdraw()
        self.in_tray = True
        if not quiet and not self.tray_hint_shown:
            self.tray_hint_shown = True
            self.write_log(f"{APP_TITLE} is still running in the system tray. Click its icon to open it, "
                           f"or right-click it to quit.")

    def show_from_tray(self):
        """Bring the window back (tray click, or NeverIdle opened again)."""
        if self.in_tray:
            self.in_tray = False
            self.deiconify()
            if self.cfg["window"].get("zoomed"):
                self.state("zoomed")
            self.tray.hide()
        elif self.state() == "iconic":
            self.deiconify()
        self.lift()
        self.focus_force()

    def set_close_to_tray(self, on):
        with self.lock:
            self.cfg["settings"]["close_to_tray"] = on
        self.persist()
        self.write_log("Closing the window will keep NeverIdle running in the tray." if on
                       else "Closing the window will quit NeverIdle.")

    def quit_app(self):
        """Quit completely: stop auto-rejoin, any 'Launch Selected' batch, the status
        watcher and Remote, then end the process. Roblox windows stay open."""
        if self.engine:
            self.engine.stop_evt.set()
            self.engine.wake.set()
        if getattr(self, "oneshot_stop", None):
            self.oneshot_stop.set()
        try:
            self.fps_limiter.stop_all()  # never leave a Roblox window paused
        except Exception:
            pass
        self.watcher.stop_evt.set()
        self.watcher.network_wake.set()
        self.watcher.wake.set()
        try:
            if self.web:
                self.web.stop()
        except Exception:
            pass
        try:
            self.stat_store.save()
        except Exception:
            pass
        if not self.in_tray:  # hidden: its spot was saved when it went to the tray
            try:
                self.save_window_geometry()
            except Exception:
                pass
        try:
            self.tray.remove_now()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
        shutdown(self.lock)


def shutdown(lock=None):
    """End the process right now, so no background thread can launch or rejoin anything
    after the window is gone. Waits (up to 5s) for a config save in progress to finish."""
    if lock is not None:
        lock.acquire(timeout=5)  # never released: we're exiting
    os._exit(0)


if __name__ == "__main__":
    if os.name != "nt":
        print("This only runs on Windows.")
        sys.exit(1)
    enable_dpi_awareness()
    # own taskbar identity, so Windows shows the app logo instead of pythonw's
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except (AttributeError, OSError):
        pass
    if already_running():
        sys.exit(0)
    try:
        migrate_data()
    except Exception:
        pass  # worst case it starts fresh; the old files are still where they were
    app = App()
    if not FROZEN and "--source" not in sys.argv:
        app.after(1000, lambda: threading.Thread(target=prepare_local_app, daemon=True).start())
    if "--minimized" in sys.argv:  # started with Windows
        if app.cfg["settings"].get("close_to_tray"):
            app.hide_to_tray(quiet=True)
        else:
            app.iconify()
    app.mainloop()
    shutdown(app.lock)  # the window is gone however it was closed: end every thread with it
