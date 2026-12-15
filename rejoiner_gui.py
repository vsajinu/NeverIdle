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

Settings and accounts are saved to config.json next to this file.
"""

import base64
import collections
import ctypes
import hashlib
import hmac
import ipaddress
import json
import os
import queue
import random
import re
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import tkinter as tk
from tkinter import messagebox, ttk

try:
    import psutil
    import requests
except ImportError:
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("Missing packages", "Run this first:\n\npip install requests psutil")
    sys.exit(1)

APP_TITLE = "NeverIdle"
APP_VERSION = "1.1.1"
GITHUB_REPO = "vsajinu/NeverIdle"  # releases (the installer) and the update check
FROZEN = getattr(sys, "frozen", False)  # running as the installed NeverIdle.exe
HERE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
RES = Path(getattr(sys, "_MEIPASS", HERE))  # bundled files (logo) inside the exe build
_LOCAL = Path(os.environ.get("LOCALAPPDATA", str(HERE)))
DATA_DIR = _LOCAL / "NeverIdle"               # accounts, stats, logs, browser profiles
OLD_DATA_DIR = _LOCAL / "RobloxAutoRejoiner"  # where versions before 1.0 kept them
CONFIG_PATH = DATA_DIR / "config.json"
LOG_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "Roblox" / "logs"
PROC_NAME = "robloxplayerbeta.exe"
HEARTBEAT_SEC = 10 * 60  # how often the log says "all good"
AUTH_URL = "https://auth.roblox.com/v1/authentication-ticket"
USER_URL = "https://users.roblox.com/v1/users/authenticated"
SHARE_URL = "https://apis.roblox.com/sharelinks/v1/resolve-link"
PLACE_LAUNCHER = "https://assetgame.roblox.com/game/PlaceLauncher.ashx"
PRESENCE_URL = "https://presence.roblox.com/v1/presence/users"
PRESENCE_EVERY_SEC = 20  # how often the in-game dots refresh
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"

DEFAULT_SETTINGS = {
    "check_interval_sec": 30,
    "seconds_between_launches": 3,  # start to start; see MIN_LAUNCH_GAP
    "launch_timeout_sec": 90,
    "min_seconds_between_rejoins": 20,
    "join_timeout_sec": 150,  # launched but never got into a game -> rejoin
    "auto_start": False,      # press Start by itself when the app opens
    "roblox_version": "newest",  # or "previous": the version before the newest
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
    r"Lost connection with reason",          # internet drop / server lost (277, 17...)
    r"Sending disconnect with reason",
    r"Disconnection Notification",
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
SELECT = "#0078d4"    # Windows blue
CARD = FIELD          # panels
ROW_ALT = FIELD       # no stripes
ACCENT = "#0078d4"
ACCENT_HOVER = "#4ca0e8"
PINK = "#ff6b6b"
CYAN = "#22d3ee"
GREEN = "#34d399"
YELLOW = "#fbbf24"
RED = "#f87171"
FONT = "Segoe UI"


def _mix(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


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

    def _show(self, title, message, kind, buttons, parent=None, **_):
        parent = parent or tk._default_root
        win = tk.Toplevel(parent)
        win.withdraw()
        win.title(title or APP_TITLE)
        win.resizable(False, False)
        win.configure(bg=BG)
        if parent is not None and parent.winfo_viewable():
            win.transient(parent)
        result = {"value": buttons[-1][1]}  # closing the window = last button (No / OK)
        body = ttk.Frame(win, padding=(px(18), px(16), px(18), px(14)))
        body.pack(fill="both", expand=True)
        glyph, color = self.ICONS[kind]
        tk.Label(body, text=glyph, bg=BG, fg=globals()[color], font=(FONT, 20, "bold")).grid(
            row=0, column=0, sticky="n", padx=(0, px(14)))
        ttk.Label(body, text=message, wraplength=px(420), justify="left").grid(
            row=0, column=1, sticky="w")
        row = ttk.Frame(body)
        row.grid(row=1, column=0, columnspan=2, sticky="e", pady=(px(16), 0))

        def pick(value):
            result["value"] = value
            win.destroy()

        first = None
        for label, value in buttons:
            b = ttk.Button(row, text=label, command=lambda v=value: pick(v),
                           style="Accent.TButton" if first is None else "TButton")
            b.pack(side="left", padx=(px(8), 0))
            first = first or b
        win.bind("<Return>", lambda e: pick(buttons[0][1]))
        win.bind("<Escape>", lambda e: pick(buttons[-1][1]))
        win.protocol("WM_DELETE_WINDOW", lambda: pick(buttons[-1][1]))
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
        win.wait_window()
        return result["value"]

    def showinfo(self, title=None, message="", **kw):
        return self._show(title, message, "info", [("OK", "ok")], **kw)

    def showwarning(self, title=None, message="", **kw):
        return self._show(title, message, "warning", [("OK", "ok")], **kw)

    def showerror(self, title=None, message="", **kw):
        return self._show(title, message, "error", [("OK", "ok")], **kw)

    def askyesno(self, title=None, message="", **kw):
        return self._show(title, message, "question", [("Yes", True), ("No", False)], **kw)

    def askokcancel(self, title=None, message="", **kw):
        return self._show(title, message, "question", [("OK", True), ("Cancel", False)], **kw)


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
            item.bind("<Enter>", lambda e, w=item: w.configure(bg=SELECT))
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


APP_ID = "NeverIdle.App"  # Windows taskbar identity (groups and pins the app; the installer's
# shortcuts carry the same id). Changing it makes Windows forget icons it cached for the old one.
APP_ICON = RES / "logo.ico"        # window, taskbar and pinned icon
APP_LOGO = RES / "logo-icon.png"   # same logo as an image (phone page icon, setup wizard)


def launch_command(minimized=False):
    """The command that starts this app: NeverIdle.exe, or pythonw + this script."""
    if FROZEN:
        cmd = f'"{sys.executable}"'
    else:
        pyw = Path(sys.executable).with_name("pythonw.exe")
        cmd = f'"{pyw if pyw.exists() else sys.executable}" "{Path(__file__).resolve()}"'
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
    old_cfg = Path(__file__).resolve().parent / "config.json"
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
    hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
    if hwnd:
        ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    return True


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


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
        if FROZEN:
            put(3, f"{sys.executable},0")                  # RelaunchIconResource
        elif APP_ICON.exists():
            put(3, f"{APP_ICON},0")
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
# level -> (label, color). Shown as "● SUCCESS" etc. in the activity log.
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


_SANITIZE = [
    (re.compile(r"_\|WARNING:-DO-NOT-SHARE-THIS[^\s]*"), "[cookie removed]"),
    (re.compile(r"(?i)\b(privateServerLinkCode|linkCode|code|key)=[\w-]+"), r"\1=[removed]"),
    (re.compile(r"(?i)\b[A-Z]:\\Users\\[^\\\s]+"), r"C:\\Users\\[user]"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "[ip]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[email]"),
]


def sanitize(text, names):
    """For exported logs: usernames -> Account01.., and no cookies, links, paths, IPs."""
    for real, alias in sorted(names.items(), key=lambda kv: -len(kv[0])):
        if real:
            text = re.sub(re.escape(real), alias, text, flags=re.IGNORECASE)
    for pat, repl in _SANITIZE:
        text = pat.sub(repl, text)
    return text


class ActivityLog:
    """This session's activity: one JSON-lines file per day while the app runs.
    Emptied when the app quits and again when it opens, so old events never show."""

    MAX = 2000  # kept in memory / shown at most

    def __init__(self):
        self.entries = []
        self.next_id = 1
        self.cleared = 0  # bumped by clear(), so the phone page knows to start over
        # Every launch starts with an empty log. The app also clears it when you quit, but
        # this catches a crash, Task Manager or a Windows shutdown that skipped that.
        self.clear()
        self.cleared = 0

    def add(self, level, name, text):
        e = {"id": self.next_id, "t": time.time(), "lv": level, "n": name or "", "m": text}
        self.next_id += 1
        self.entries.append(e)
        try:
            ACTIVITY_DIR.mkdir(parents=True, exist_ok=True)
            with open(ACTIVITY_DIR / (time.strftime("%Y-%m-%d") + ".jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({k: e[k] for k in ("t", "lv", "n", "m")}) + "\n")
        except OSError:
            pass
        return e

    def clear(self):
        """Forget every event: in memory and the saved day files."""
        self.entries = []
        self.cleared += 1
        if ACTIVITY_DIR.exists():
            for f in ACTIVITY_DIR.glob("*.jsonl"):
                try:
                    f.unlink()
                except OSError:
                    pass

    def trimmed(self):
        """True (and trimmed) when there are too many entries in memory."""
        if len(self.entries) > self.MAX + 200:
            self.entries = self.entries[-self.MAX:]
            return True
        return False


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
                troughcolor=FIELD, selectbackground=SELECT, selectforeground=FG,
                insertcolor=FG, arrowcolor=FG, font=(FONT, 10))
    s.map(".", foreground=[("disabled", FG_DIM)])
    # flat square buttons: window-coloured, thin dark edge, lighter on hover.
    # Start / Stop / Kill look the same, only their text is coloured.
    for name, fg, bold in (("TButton", FG, False), ("Accent.TButton", "#6fd08c", True),
                           ("Danger.TButton", PINK, True), ("CardDanger.TButton", PINK, True)):
        s.configure(name, background=BTN, foreground=fg, bordercolor=BORDER,
                    lightcolor=BTN, darkcolor=BTN, focuscolor=BTN, borderwidth=1,
                    padding=(px(14) if bold else px(10), px(4)),
                    font=(FONT, 10, "bold") if bold else (FONT, 10),
                    width=-4)  # size to the text (theme default is a wide minimum)
        s.map(name, background=[("disabled", BTN), ("pressed", BTN_PRESSED), ("active", BTN_HOVER)],
              lightcolor=[("pressed", BTN_PRESSED), ("active", BTN_HOVER)],
              darkcolor=[("pressed", BTN_PRESSED), ("active", BTN_HOVER)],
              foreground=[("disabled", FG_DIM)])
    s.configure("Card.TFrame", background=CARD)
    s.configure("Card.TLabel", background=CARD, foreground=FG)
    s.configure("CardDim.TLabel", background=CARD, foreground=FG_DIM, font=(FONT, 9))
    s.configure("Section.TLabel", background=BG, foreground=FG_DIM, font=(FONT, 9, "bold"))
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
    s.map("Treeview", background=[("selected", SELECT)])
    # the accounts list and its Online column: no frame element (it insets the content
    # 2px), so the two sit flush and their header bars join into one
    s.layout("Flush.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    s.map("Flush.Treeview", background=[("selected", SELECT)])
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


# ================================================================ bubbly look
# Rounded, pill-shaped buttons and soft rounded cards. Needs Pillow (for smooth,
# anti-aliased curves). Off by default ("rounded" in config.json): the app uses the flat
# square look. Toggle it with "✨ Bubbly Look" in Settings.
try:
    from PIL import Image as _PILImage, ImageDraw as _PILDraw, ImageTk as _PILTk
except ImportError:
    _PILImage = None

BUBBLY = False  # set at startup from config


def rounded_image(w, h, r, fill, outline=None, width=1, ss=4):
    """Smooth rounded rectangle as a Tk image (drawn 4x bigger, then scaled down)."""
    img = _PILImage.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    _PILDraw.Draw(img).rounded_rectangle(
        (0, 0, w * ss - 1, h * ss - 1), radius=r * ss, fill=fill,
        outline=outline, width=width * ss if outline else 0)
    return _PILTk.PhotoImage(img.resize((w, h), _PILImage.LANCZOS))


def apply_bubbly(root):
    """Swap the flat button look for pill-shaped buttons."""
    global BUBBLY
    BUBBLY = True
    s = ttk.Style(root)
    r = px(13)
    size = 2 * r + 4
    keep = root._bubble_imgs = []

    def pill(name, fill, hover, pressed, edge, hover_edge, disabled=BG, disabled_edge=BORDER, outside=BG):
        imgs = [rounded_image(size, size, r, c, e, px(1)) for c, e in
                ((fill, edge), (hover, hover_edge), (pressed, hover_edge), (disabled, disabled_edge))]
        keep.extend(imgs)
        s.element_create(f"{name}.pill", "image", imgs[0],
                         ("disabled", imgs[3]), ("pressed", imgs[2]), ("active", imgs[1]),
                         border=r, padding=(px(2), px(1)), sticky="nsew")
        s.layout(name, [(f"{name}.pill", {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [
                ("Button.label", {"sticky": "nsew"})]})]})])
        # corners outside the pill show the window colour, not a square
        s.configure(name, background=outside, padding=(px(8), px(4)))
        s.map(name, background=[("disabled", outside), ("pressed", outside), ("active", outside)])

    pill("TButton", BTN, BTN_HOVER, SELECT, BORDER, ACCENT)
    pill("Card.TButton", BTN, BTN_HOVER, SELECT, BORDER, ACCENT, CARD, BORDER, outside=CARD)  # on a panel
    pill("Accent.TButton", ACCENT, ACCENT_HOVER, PINK, ACCENT_HOVER, "#9cc9f0", BTN, BORDER)
    pill("Danger.TButton", "#3a1626", "#5a1e3a", PINK, PINK, "#f9a8d4", BTN, BORDER)
    pill("CardDanger.TButton", "#3a1626", "#5a1e3a", PINK, PINK, "#f9a8d4", BTN, BORDER, outside=CARD)
    s.configure("Accent.TButton", padding=(px(14), px(4)))
    s.configure("Danger.TButton", padding=(px(14), px(4)))
    # comfier list
    s.configure("Treeview", rowheight=px(34))
    # slim rounded-looking scrollbar
    s.configure("Vertical.TScrollbar", gripcount=0, arrowsize=px(10), width=px(10),
                background=BTN_HOVER, troughcolor=CARD, bordercolor=CARD,
                lightcolor=BTN_HOVER, darkcolor=BTN_HOVER)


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


def make_card(parent):
    """A card panel. Returns (outer, inner): pack/grid the outer one, put content in
    the inner one. Bubbly: soft rounded corners; classic: square with a thin border."""
    if not BUBBLY:
        f = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=EDGE)
        return f, f
    # Plain frame + 4 pre-drawn corner pieces + thin border strips, all pinned with
    # place(): resizing only moves them, nothing is ever redrawn (that was the lag).
    r, line = px(18), px(1)
    corners = _card_corners(parent.winfo_toplevel(), r, line)
    outer = tk.Frame(parent, bg=CARD, bd=0, highlightthickness=0)
    for kw in ({"x": 0, "y": 0, "relwidth": 1, "height": line},
               {"x": 0, "rely": 1, "y": -line, "relwidth": 1, "height": line},
               {"x": 0, "y": 0, "width": line, "relheight": 1},
               {"relx": 1, "x": -line, "y": 0, "width": line, "relheight": 1}):
        tk.Frame(outer, bg=BORDER, bd=0, highlightthickness=0).place(**kw)
    for img, (relx, rely, anchor) in zip(corners, ((0, 0, "nw"), (1, 0, "ne"),
                                                    (0, 1, "sw"), (1, 1, "se"))):
        tk.Label(outer, image=img, bg=BG, bd=0, highlightthickness=0).place(
            relx=relx, rely=rely, anchor=anchor)
    inner = tk.Frame(outer, bg=CARD)  # made last, so it sits above the corner pieces
    pad = px(7)  # keeps the square inner frame clear of the rounded corners
    inner.pack(fill="both", expand=True, padx=pad, pady=pad)
    return outer, inner


def _card_corners(root, r, line):
    """The 4 rounded corner pieces (nw, ne, sw, se) of a card, drawn once and cached."""
    cache = root.__dict__.setdefault("_card_corner_cache", {})
    if (r, line) not in cache:
        full = _PILImage.new("RGBA", (2 * r * 4, 2 * r * 4), (0, 0, 0, 0))
        _PILDraw.Draw(full).rounded_rectangle(
            (0, 0, 2 * r * 4 - 1, 2 * r * 4 - 1), radius=r * 4, fill=CARD,
            outline=BORDER, width=line * 4)
        full = full.resize((2 * r, 2 * r), _PILImage.LANCZOS)
        cache[(r, line)] = [_PILTk.PhotoImage(full.crop(box)) for box in
                            ((0, 0, r, r), (r, 0, 2 * r, r), (0, r, r, 2 * r), (r, r, 2 * r, 2 * r))]
    return cache[(r, line)]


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
    try:
        gap = int(settings.get("seconds_between_launches", MIN_LAUNCH_GAP))
    except (TypeError, ValueError):
        gap = MIN_LAUNCH_GAP
    settings["seconds_between_launches"] = max(MIN_LAUNCH_GAP, min(120, gap))
    return settings


def load_config():
    cfg = {}
    if CONFIG_PATH.exists():
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    top_place = cfg.get("place_id")
    top_code = cfg.get("private_server_link_code") or ""
    accounts = []
    plain_found = locked = False
    for a in cfg.get("accounts", []):
        stored = (a.get("cookie") or "").strip()
        if not stored or stored.startswith("PASTE"):
            continue  # skip example placeholders
        try:
            cookie = decrypt_cookie(stored).strip()
        except (OSError, ValueError):
            locked = True  # encrypted by another Windows user / PC: can't be used here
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
        })
    if locked:  # keep the original before a save drops those accounts
        backup = CONFIG_PATH.with_name("config.undecryptable.json")
        if not backup.exists():
            backup.write_bytes(CONFIG_PATH.read_bytes())
    result = {
        "settings": fix_settings({**DEFAULT_SETTINGS, **cfg.get("settings", {})}),
        # always keep the built-in patterns; anything extra in config.json is added on top
        "disconnect_patterns": DEFAULT_PATTERNS + [
            p for p in cfg.get("disconnect_patterns", [])
            if p not in DEFAULT_PATTERNS and p not in RETIRED_PATTERNS],
        "accounts": accounts,
        "hide_usernames": bool(cfg.get("hide_usernames", False)),
        "log_collapsed": bool(cfg.get("log_collapsed", False)),
        "rounded": bool(cfg.get("rounded", False)),  # was "bubbly" (on by default)
        "onboarded": bool(cfg.get("onboarded", False)),  # the first-run setup wizard was done
        "game_names": dict(cfg.get("game_names", {})),  # place id -> game name (cache)
        # main window size/position ("WxH+X+Y") and whether it was maximized, at last close
        "window": {k: v for k, v in dict(cfg.get("window") or {}).items()
                   if k in ("geometry", "zoomed")},
        # phone view: off by default, home network / Tailscale only, locked behind a random
        # key; controlling from the phone has to be turned on separately
        "web": {"enabled": False, "port": 8765, "control": False, **cfg.get("web", {}),
                "key": cfg.get("web", {}).get("key") or secrets.token_urlsafe(16)},
    }
    if plain_found:
        save_config(result)  # encrypt cookies left in plain text by older versions
    return result


def save_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    disk = {**cfg, "accounts": [{**a, "cookie": encrypt_cookie(a.get("cookie", ""))}
                                for a in cfg.get("accounts", [])]}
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


def get_user(cookie):
    r = session_for(cookie).get(USER_URL, timeout=15)
    if r.status_code == 401:
        raise RuntimeError("Cookie is invalid or expired.")
    r.raise_for_status()
    return r.json()


def get_presence(cookie, uid):
    """Roblox presence type for this user: 0 offline, 1 online (site/app), 2 in game,
    3 in Studio, 4 invisible. Asked with the account's own cookie so privacy
    settings never hide it."""
    r = post_csrf(session_for(cookie), PRESENCE_URL, json={"userIds": [uid]})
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


def grab_singleton_mutex():
    """Hold Roblox's single-instance mutex so every client thinks it's the only one."""
    global _mutex_handle
    if os.name != "nt":
        return True
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    _mutex_handle = kernel32.CreateMutexW(None, True, "ROBLOX_singletonMutex")
    if kernel32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return True
    # Already exists (e.g. this app was restarted with Roblox still open): take it over.
    # 0 = WAIT_OBJECT_0, 0x80 = WAIT_ABANDONED (the previous run of this app closed).
    return kernel32.WaitForSingleObject(_mutex_handle, 0) in (0, 0x80)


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


def _roblox_procs():
    """Every RobloxPlayerBeta.exe as a dict:
    pid, tray (started as Roblox's tray process), game (has a game window),
    started (time), exe (install path)."""
    classes = _window_classes_by_pid()
    out = []
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower() != PROC_NAME:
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
        return p.is_running() and p.name().lower() == PROC_NAME
    except psutil.Error:
        return False


KILLED_PIDS = {}   # pid -> when we killed it, so the dots go offline right away
KILL_WAKE = []     # events to set after a kill (the presence watcher's)
KILL_GRACE_SEC = 180  # Roblox's presence API keeps saying "in game" for a while after a kill


def kill(pid):
    if not pid:
        return
    try:
        psutil.Process(pid).kill()
    except psutil.Error:
        pass
    KILLED_PIDS[pid] = time.time()
    for ev in KILL_WAKE:
        ev.set()


def internet_ok():
    """True if Roblox's site answers at all (any HTTP status counts)."""
    try:
        requests.head("https://www.roblox.com/", timeout=6)
        return True
    except requests.RequestException:
        return False


# -------------------------------------------------------------- Roblox version
# Settings -> Roblox Version. Newest launches through Roblox's own launcher, which updates
# first. Previous runs the version before the newest, straight from a saved copy.
# Roblox deletes the old version when it updates and no longer publishes old version ids
# (its deploy history says "version-hidden"), so NeverIdle keeps its own copy of each
# version it finds installed, the newest two.
ROBLOX_VERSIONS_DIR = _LOCAL / "Roblox" / "Versions"
SAVED_VERSIONS_DIR = DATA_DIR / "RobloxVersions"
SAVED_VERSIONS_FILE = SAVED_VERSIONS_DIR / "versions.json"  # [{"hash", "version"}], oldest first
CLIENT_VERSION_URL = "https://clientsettingscdn.roblox.com/v2/client-version/WindowsPlayer"
KEEP_VERSIONS = 2
ROBLOX_INSTALLERS = {"robloxplayerlauncher.exe", "robloxplayerinstaller.exe"}
_versions_lock = threading.Lock()
_live_version = {"at": 0.0, "val": None}


def saved_versions():
    """Saved copies that are complete, oldest first."""
    try:
        data = json.loads(SAVED_VERSIONS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [v for v in data if isinstance(v, dict) and v.get("hash")
            and (SAVED_VERSIONS_DIR / v["hash"] / "RobloxPlayerBeta.exe").exists()]


def live_roblox_version():
    """(version id, version number) Roblox currently serves, or None if unknown."""
    if time.time() - _live_version["at"] > 600:
        _live_version["at"] = time.time()
        try:
            d = requests.get(CLIENT_VERSION_URL, timeout=8).json()
            _live_version["val"] = (d["clientVersionUpload"], d.get("version", ""))
        except Exception:
            pass  # keep the last answer
    return _live_version["val"]


def previous_version():
    """The saved version just before the newest one, or None if there isn't one yet."""
    saved = saved_versions()
    live = live_roblox_version()
    newest = live[0] if live else (saved[-1]["hash"] if saved else None)
    older = [v for v in saved if v["hash"] != newest]
    return older[-1] if older else None


def version_label(v):
    return v.get("version") or v["hash"]


def _in_use(folder):
    for p in psutil.process_iter(["exe"]):
        try:
            if p.info["exe"] and Path(p.info["exe"]).is_relative_to(folder):
                return True
        except (ValueError, OSError):
            pass
    return False


def save_installed_versions():
    """Copy any installed Roblox version not saved yet; keep the newest KEEP_VERSIONS.
    Returns the labels of the versions just saved."""
    import shutil
    with _versions_lock:
        if any((p.info["name"] or "").lower() in ROBLOX_INSTALLERS
               for p in psutil.process_iter(["name"])):
            return []  # mid-update: the new folder may be half written
        saved = saved_versions()
        known = {v["hash"] for v in saved}
        try:
            found = [d for d in ROBLOX_VERSIONS_DIR.iterdir()
                     if d.name.startswith("version-") and d.name not in known
                     and (d / "RobloxPlayerBeta.exe").exists()]
        except OSError:
            found = []
        found.sort(key=lambda d: (d / "RobloxPlayerBeta.exe").stat().st_mtime)
        live = live_roblox_version()
        added = []
        for d in found:
            tmp = SAVED_VERSIONS_DIR / (d.name + ".partial")
            try:
                shutil.rmtree(tmp, ignore_errors=True)
                shutil.copytree(d, tmp)
                tmp.rename(SAVED_VERSIONS_DIR / d.name)
            except OSError:
                shutil.rmtree(tmp, ignore_errors=True)
                continue
            v = {"hash": d.name, "version": live[1] if live and live[0] == d.name else ""}
            saved.append(v)
            added.append(version_label(v))
        while len(saved) > KEEP_VERSIONS:  # drop the oldest, unless a window still runs it
            folder = SAVED_VERSIONS_DIR / saved[0]["hash"]
            if _in_use(folder):
                break
            shutil.rmtree(folder, ignore_errors=True)
            saved.pop(0)
        if added or len(saved) != len(known):
            SAVED_VERSIONS_DIR.mkdir(parents=True, exist_ok=True)
            SAVED_VERSIONS_FILE.write_text(json.dumps(saved, indent=2), encoding="utf-8")
        return added


def launch_roblox(uri, settings):
    """Open a roblox-player: launch link on the version picked in Settings. Returns
    (the folder of the version it runs, or None for Roblox's own launcher, a note for the log)."""
    if settings.get("roblox_version") == "previous":
        prev = previous_version()
        if prev:
            folder = SAVED_VERSIONS_DIR / prev["hash"]
            subprocess.Popen([str(folder / "RobloxPlayerBeta.exe"), uri], cwd=str(folder),
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
            return folder, f"on the previous Roblox version ({version_label(prev)})"
        os.startfile(uri)
        return None, ("on the newest Roblox version: no previous version is saved yet "
                      "(NeverIdle saves one when Roblox updates)")
    try:
        save_installed_versions()  # the launcher may update now and delete this version
    except Exception:
        pass
    os.startfile(uri)
    return None, ""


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
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return last_userid(f.read())
    except OSError:
        return None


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


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def devtools_up(port):
    try:
        return requests.get(f"http://127.0.0.1:{port}/json/version", timeout=1).ok
    except requests.RequestException:
        return False


class DevTools:
    """Minimal Chrome DevTools connection (one page or the whole browser)."""

    def __init__(self, ws_url):
        try:
            import websocket  # pip install websocket-client
        except ImportError:
            raise RuntimeError("Run this first:  pip install websocket-client")
        self.ws = websocket.create_connection(ws_url, timeout=10, suppress_origin=True)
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


def start_profile_browser(profile, url="about:blank"):
    """Open (or reuse) the Chrome window for this profile folder.
    Returns (debug port, True if it was already open)."""
    exe = find_browser()
    if not exe:
        raise RuntimeError("Couldn't find Chrome or Edge.")
    profile.mkdir(parents=True, exist_ok=True)
    port_file = profile / "rejoiner_port.txt"
    # Already open? A second launch with the same profile would just hand off to the
    # running one and ignore our port, so reuse it instead.
    try:
        port = int(port_file.read_text())
    except (OSError, ValueError):
        port = 0
    if port and devtools_up(port):
        return port, True
    port = free_port()
    port_file.write_text(str(port))
    import subprocess
    subprocess.Popen([exe, f"--user-data-dir={profile}", f"--remote-debugging-port={port}",
                      "--no-first-run", "--no-default-browser-check", url], close_fds=True)
    deadline = time.time() + 20
    while not devtools_up(port):
        if time.time() > deadline:
            raise RuntimeError("The browser didn't start.")
        time.sleep(0.3)
    return port, False


def page_devtools(port):
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            targets = requests.get(f"http://127.0.0.1:{port}/json/list", timeout=3).json()
        except (requests.RequestException, ValueError):
            targets = []
        page = next((t for t in targets if t.get("type") == "page"), None)
        if page:
            return DevTools(page["webSocketDebuggerUrl"])
        time.sleep(0.3)
    raise RuntimeError("Couldn't talk to the browser.")


def open_browser_as(acc):
    """Open a Chrome window logged in as this account (blocking; run in a thread)."""
    port, already_open = start_profile_browser(BROWSER_DIR / acc["id"])
    dt = page_devtools(port)
    try:
        # log in by putting the account's cookie into this profile, then open Roblox
        dt.call("Network.setCookie", name=".ROBLOSECURITY", value=acc["cookie"],
                domain=".roblox.com", path="/", secure=True, httpOnly=True,
                expires=time.time() + 365 * 86400)
        if already_open:
            dt.call("Target.createTarget", url="https://www.roblox.com/home")
        else:
            dt.call("Page.navigate", url="https://www.roblox.com/home")
    finally:
        dt.close()


def login_with_browser(acc_id, cancelled, timeout=15 * 60):
    """Open a fresh Chrome window on the Roblox login page and wait for you to log in.
    Returns (cookie, roblox username), or None if the window was closed first.
    The login is kept in that profile, so the Browser button reuses it later."""
    profile = BROWSER_DIR / acc_id
    port, _ = start_profile_browser(profile, "https://www.roblox.com/login")
    deadline = time.time() + timeout
    tried = set()
    while time.time() < deadline and not cancelled.is_set():
        time.sleep(1.5)
        if not devtools_up(port):
            return None  # closed without logging in
        try:
            dt = page_devtools(port)
        except RuntimeError:
            continue
        try:
            cookies = dt.call("Network.getCookies", urls=["https://www.roblox.com/"])["cookies"]
        except Exception:
            cookies = []
        finally:
            dt.close()
        cookie = next((c["value"] for c in cookies if c["name"] == ".ROBLOSECURITY"), None)
        if not cookie or cookie in tried:
            continue
        tried.add(cookie)
        try:
            name = get_user(cookie)["name"]
        except Exception:
            continue  # half-finished login, keep waiting
        # Close that window. This does NOT log out: the cookie stays valid.
        try:
            ver = requests.get(f"http://127.0.0.1:{port}/json/version", timeout=3).json()
            b = DevTools(ver["webSocketDebuggerUrl"])
            try:
                b.call("Browser.close")
            except Exception:
                pass
            b.close()
        except Exception:
            pass
        return cookie, name
    return None


def remove_browser_profile(acc_id):
    import shutil
    shutil.rmtree(BROWSER_DIR / acc_id, ignore_errors=True)


# ===================================================================== phone view
def lan_ip():
    """This PC's address on the local network (no packets are actually sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def tailscale_ip():
    """This PC's Tailscale address (100.64.0.0/10), or None if Tailscale isn't connected.
    Lets the phone view work away from home: the phone just needs Tailscale too."""
    found = None
    try:
        for name, addrs in psutil.net_if_addrs().items():
            for a in addrs:
                if a.family != socket.AF_INET:
                    continue
                parts = a.address.split(".")
                if parts[0] == "100" and 64 <= int(parts[1]) <= 127:
                    if "tailscale" in name.lower():
                        return a.address
                    found = found or a.address
    except (OSError, ValueError, IndexError):
        pass
    return found


WEB_PAGE = """<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#292929">
<title>NeverIdle</title>
<meta name="apple-mobile-web-app-title" content="NeverIdle">
<link rel="icon" type="image/png" href="/icon.png">
<link rel="apple-touch-icon" href="/icon.png">
<style>
  /* same colors and flat square look as the desktop app */
  :root { --bg:#292929; --card:#1e1f28; --field:#3a3a3a; --row:#2c2d38; --edge:#828790; --border:#0d0d0d;
          --hover:#3a3a3a; --fg:#ffffff; --dim:#a0a0a0; --faint:#8a8a8a; --good:#6fd08c; --warn:#fbbf24;
          --bad:#ff6b6b; --red:#f87171; --cyan:#22d3ee; --blue:#60a5fa; --accent:#4ca0e8; --select:#0078d4; }
  * { box-sizing:border-box; -webkit-tap-highlight-color:transparent; }
  html, body { height:100%; }
  body { margin:0; background:var(--bg); color:var(--fg); font:14px/1.4 -apple-system, "Segoe UI", Roboto, sans-serif;
         height:100vh; height:100dvh; overflow:hidden; display:flex; flex-direction:column;
         padding:calc(6px + env(safe-area-inset-top)) 10px calc(8px + env(safe-area-inset-bottom)); }
  header { display:flex; align-items:center; gap:10px; padding:4px 2px 8px; flex:none; }
  header img { width:30px; height:30px; border-radius:6px; }
  header h1 { font-size:17px; margin:0; flex:1; }
  .pill { font-size:12px; font-weight:700; padding:4px 11px; background:var(--bg);
          border:1px solid var(--border); color:var(--dim); white-space:nowrap; }
  .pill.live { color:var(--good); }
  .tabs { display:flex; gap:6px; flex:none; margin-bottom:8px; }
  .tabs button { flex:1; font-family:inherit; font-size:14px; color:var(--fg); background:var(--bg);
                 border:1px solid var(--border); border-radius:0; padding:8px 0; }
  .tabs button.on { background:var(--select); border-color:var(--select); }
  .view { display:none; flex:1 1 0; min-height:0; flex-direction:column; gap:8px; }
  .view.on { display:flex; }
  .card { background:var(--card); border:1px solid var(--edge); padding:10px 12px;
          display:flex; flex-direction:column; min-height:0; }
  .title { display:flex; align-items:center; gap:8px; font-size:11px; font-weight:700; letter-spacing:.06em;
           color:var(--faint); margin-bottom:6px; flex:none; }
  .title .sub { color:var(--faint); font-weight:400; letter-spacing:0; }
  .scroll { overflow-y:auto; -webkit-overflow-scrolling:touch; overscroll-behavior:contain; min-height:0; }
  /* accounts: like the desktop list, a white header bar edge to edge, no title */
  #accCard { flex:0 1 auto; max-height:46%; padding:0; }
  .thead, .acc .top { display:flex; align-items:center; gap:10px; }
  .thead { background:#fff; color:#000; font-size:13px; padding:7px 12px; flex:none; }
  .thead .n, .acc .n { flex:1; min-width:0; }
  .thead .rt, .acc .rt { width:60px; text-align:right; }
  .thead .on, .acc .on { width:48px; display:flex; justify-content:center; }
  .acc { padding:8px 12px; border-top:1px solid var(--row); }
  .acc:first-child { border-top:0; }
  .acc .n { font-weight:600; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .acc .n.off { color:var(--faint); }
  .acc .ck { color:var(--dim); font-weight:400; margin-left:8px; }
  .acc .rt { color:var(--fg); font-variant-numeric:tabular-nums; font-size:13px; }
  .acc .meta { color:var(--dim); font-size:12px; margin:2px 0 0; }
  .acc .meta.good { color:var(--good); } .acc .meta.warn { color:var(--warn); }
  .acc .meta.bad { color:var(--bad); }
  .dot { width:10px; height:10px; border-radius:50%; flex:none; background:transparent; }
  .dot.game { background:#22c55e; } .dot.online { background:#3b82f6; }
  .good { color:var(--good); } .warn { color:var(--warn); } .bad { color:var(--bad); } .idle { color:var(--dim); }
  #logCard { flex:1 1 0; }
  /* search gets its own full-width row; the filters sit in a row under it */
  .tools { display:flex; flex-wrap:wrap; gap:6px; flex:none; margin-bottom:6px; }
  .tools input, .tools select { min-width:0; font-family:inherit; color:var(--fg); background:var(--field);
          border:1px solid var(--field); border-radius:0; outline:none; }
  .tools input { flex:1 1 100%; font-size:16px; padding:8px 12px; }  /* 16px: no iPhone zoom */
  .tools input::placeholder { color:var(--faint); }
  .tools input:focus { border-color:var(--select); }
  .tools select { flex:1 1 auto; font-size:13px; padding:6px 10px; text-overflow:ellipsis; }
  .chip { font-family:inherit; font-size:13px; color:var(--fg); background:var(--bg); border:1px solid var(--border);
          border-radius:0; padding:6px 14px; white-space:nowrap; }
  .chip:active { background:var(--hover); }
  #log { flex:1; font:11.5px/1.55 ui-monospace, "Cascadia Mono", Menlo, Consolas, monospace; }
  #log .l { padding:2px 0 2px 2px; word-break:break-word; }
  #log .l:active { background:var(--select); }
  #log .t { color:var(--faint); } #log .nm { color:var(--cyan); font-weight:700; }
  #log .day { color:var(--faint); text-align:center; margin:6px 0 2px; font-size:11px; }
  .lv-success { color:#34d399; } .lv-info { color:var(--blue); } .lv-warning { color:var(--warn); }
  .lv-error { color:var(--red); } .lv-retry { color:var(--accent); } .m-error { color:#fca5a5; }
  mark { background:#264f78; color:inherit; }
  .grid { display:grid; grid-template-columns:1fr 1fr; gap:8px; flex:none; }
  .stat { background:var(--card); border:1px solid var(--edge); padding:10px 12px; }
  .stat .v { font-size:21px; font-weight:800; }
  .stat .k { font-size:12px; margin-top:1px; } .stat .s { font-size:11px; color:var(--dim); }
  .c-accent { color:var(--accent); } .c-cyan { color:var(--cyan); } .c-good { color:#34d399; }
  .c-bad { color:var(--bad); } .c-warn { color:var(--warn); }
  .srow { padding:8px 2px; border-top:1px solid var(--row); font-size:12.5px; }
  .srow:first-child { border-top:0; } .srow b { display:block; margin-bottom:3px; }
  .srow span { display:inline-block; margin-right:12px; color:var(--dim); } .srow span i { font-style:normal; color:var(--fg); }
  #bar { color:var(--dim); font-size:12px; flex:none; padding:6px 2px 0; display:flex; gap:6px; align-items:center; }
  #bar .d { color:var(--dim); } #bar.live .d { color:var(--good); } #bar.live { color:var(--fg); }
  .empty { color:var(--dim); padding:10px 4px; }
  #msg { color:#fff; background:#3a2020; border:1px solid var(--bad); padding:8px 10px;
         margin-bottom:8px; display:none; flex:none; font-size:13px; }
  .ctl { display:none; gap:6px; flex:none; }
  body.control .ctl { display:flex; }
  .ctlonly { display:none; } body.control .ctlonly { display:inline-block; }
  /* flat square buttons: window-coloured, thin dark edge; Start / Stop only colour their text */
  .btn { flex:1; font-family:inherit; font-size:14px; color:var(--fg); background:var(--bg);
         border:1px solid var(--border); border-radius:0; padding:9px 4px; white-space:nowrap; }
  .btn:active { background:var(--hover); }
  .btn:disabled { color:var(--dim); }
  .btn.go { color:var(--good); font-weight:700; }
  .btn.halt { color:var(--bad); font-weight:700; }
  .btn.danger { color:var(--bad); }
  .acc.can { cursor:pointer; }
  .acc.open { background:var(--row); }
  .acts { display:flex; gap:6px; margin:8px 0 2px; }
  .acts .btn { padding:7px 4px; font-size:13px; }
  #toast { position:fixed; left:50%; bottom:calc(24px + env(safe-area-inset-bottom)); transform:translateX(-50%);
           background:var(--select); color:#fff; font-weight:700; padding:7px 14px;
           opacity:0; transition:opacity .2s; pointer-events:none; }
</style></head>
<body>
<header><img src="/icon.png" alt=""><h1>NeverIdle</h1><span id="state" class="pill">…</span></header>
<div id="msg"></div>
<div class="tabs"><button class="on" data-v="home">Home</button><button data-v="stats">Stats</button></div>

<div class="view on" id="v-home">
  <div class="ctl">
    <button class="btn go" id="run">▶ Start</button>
    <button class="btn" id="rjall">↻ Rejoin All</button>
    <button class="btn danger" id="clall">✕ Close All</button>
  </div>
  <div class="card" id="accCard">
    <div class="thead"><span class="n">Username · Game</span><span class="rt">Runtime</span><span class="on">Online</span></div>
    <div class="scroll" id="accs"><div class="empty">Loading…</div></div>
  </div>
  <div class="card" id="logCard">
    <div class="title">✦ ACTIVITY <span class="sub" id="logcnt"></span></div>
    <div class="tools">
      <input id="q" type="search" placeholder="Search Events…" autocomplete="off">
      <select id="who"><option value="*">All Accounts</option></select>
      <button class="chip ctlonly" id="clr">Clear</button>
    </div>
    <div class="scroll" id="log"><div class="empty">No activity yet.</div></div>
  </div>
</div>

<div class="view" id="v-stats">
  <div class="scroll" style="display:flex;flex-direction:column;gap:8px">
    <div class="title" style="margin:2px 2px 0">✦ STATISTICS <span class="sub">today · longest and last disconnect: all time</span></div>
    <div class="grid" id="stats"></div>
    <div class="card"><div class="title">✦ PER ACCOUNT</div><div id="srows"></div></div>
  </div>
</div>
<div id="bar"><span class="d">●</span><span id="bartext">Connecting…</span></div>
<div id="toast">Copied</div>

<script>
const BUILD = '__BUILD__';
const q = new URLSearchParams(location.search);
if (q.get('key')) { localStorage.rejoinKey = q.get('key'); history.replaceState(null, '', location.pathname + location.hash); }
const key = localStorage.rejoinKey || '';
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let since = 0, boot = '', cleared = '', failed = 0, logs = [], query = '', who = '*';

document.querySelectorAll('.tabs button').forEach(b => b.onclick = () => {
  document.querySelectorAll('.tabs button').forEach(x => x.classList.toggle('on', x === b));
  document.querySelectorAll('.view').forEach(v => v.classList.toggle('on', v.id === 'v-' + b.dataset.v));
});
$('q').oninput = () => { query = $('q').value.trim().toLowerCase(); renderLog(true); };
$('who').onchange = () => { who = $('who').value; renderLog(true); };

function matches(l) {
  if (who !== '*' && l.name !== who) return false;
  if (query && !(l.m + ' ' + l.name + ' ' + l.label).toLowerCase().includes(query)) return false;
  return true;
}
function hl(text) {
  const t = esc(text);
  if (!query) return t;
  const lo = t.toLowerCase(), qq = esc(query).toLowerCase();
  let out = '', i = 0, j;
  while ((j = lo.indexOf(qq, i)) !== -1) { out += t.slice(i, j) + '<mark>' + t.slice(j, j + qq.length) + '</mark>'; i = j + qq.length; }
  return out + t.slice(i);
}
function line(l) {
  const tag = l.label ? '● ' + l.label.padEnd(8, ' ') : ' '.repeat(10);   // plain lines: no dot or label
  return `<div class="l" data-id="${l.id}"><span class="t">${l.time}</span> <span class="lv-${l.lv}">${tag}</span>` +
         (l.name ? `<span class="nm">${hl(l.name)}</span>  ` : '') + `<span class="${l.lv === 'error' ? 'm-error' : ''}">${hl(l.m)}</span></div>`;
}
let lastDay = null;
function renderLog(full) {
  const box = $('log');
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
  const shown = logs.filter(matches);
  if (full) {
    lastDay = null;
    box.innerHTML = shown.length ? '' : '<div class="empty">' + (logs.length ? 'Nothing matches.' : 'No activity yet.') + '</div>';
    box.insertAdjacentHTML('beforeend', shown.map(withDay).join(''));
    box.scrollTop = box.scrollHeight;
  }
  const filtered = who !== '*' || query;
  $('logcnt').textContent = filtered ? `${shown.length} of ${logs.length} events` : `${logs.length} events`;
  return atBottom;
}
function withDay(l) {
  let h = '';
  if (l.day !== lastDay) { h = `<div class="day">──  ${esc(l.day)}  ──</div>`; lastDay = l.day; }
  return h + line(l);
}
function addLogs(newLogs) {
  const lastId = logs.length ? logs[logs.length - 1].id : 0;
  newLogs = newLogs.filter(l => l.id > lastId);   // never show the same event twice
  if (!newLogs.length) return;
  const box = $('log'), atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
  logs = logs.concat(newLogs).slice(-1000);
  const add = newLogs.filter(matches);
  if (add.length) {
    if (box.querySelector('.empty')) { box.innerHTML = ''; lastDay = null; }
    box.insertAdjacentHTML('beforeend', add.map(withDay).join(''));
    if (atBottom) box.scrollTop = box.scrollHeight;
  }
  renderLog(false);
}
$('log').onclick = e => {           // tap a line to copy its message
  const el = e.target.closest('.l'); if (!el) return;
  const l = logs.find(x => String(x.id) === el.dataset.id); if (!l) return;
  copy((l.name ? l.name + ': ' : '') + l.m);
};
let toastT;
function toast(t) {
  $('toast').textContent = t; $('toast').style.opacity = 1;
  clearTimeout(toastT); toastT = setTimeout(() => $('toast').style.opacity = 0, 1400);
}
function copy(text) {
  const done = () => toast('Copied');
  if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(text).then(done); return; }
  const ta = document.createElement('textarea'); ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = 0;
  document.body.appendChild(ta); ta.select(); try { document.execCommand('copy'); done(); } catch (e) {} ta.remove();
}

let control = false, running = false, openAcc = null, accounts = [];
function renderAccounts(d) {
  accounts = d.accounts;
  if (!accounts.some(a => a.id === openAcc)) openAcc = null;
  $('accs').innerHTML = d.accounts.length ? d.accounts.map(a => `
    <div class="acc${control ? ' can' : ''}${control && a.id === openAcc ? ' open' : ''}" data-id="${esc(a.id)}">
      <div class="top"><span class="n ${a.enabled ? '' : 'off'}">${esc(a.name)}${a.enabled ? '<span class="ck">✓</span>' : ''}</span>
      <span class="rt">${esc(a.runtime)}</span><span class="on"><span class="dot ${a.presence}"></span></span></div>
      <div class="meta ${a.tag}">${esc(a.game)}${a.pid ? ' · PID ' + a.pid : ''}</div>` +
      (control && a.id === openAcc ? `<div class="acts">
        <button class="btn" data-cmd="rejoin"${a.enabled ? '' : ' disabled'}>↻ Rejoin</button>
        <button class="btn" data-cmd="toggle">${a.enabled ? '⏸ Disable' : '▶ Enable'}</button>
        <button class="btn danger" data-cmd="close">✕ Close</button></div>` : '') + `</div>`).join('')
    : '<div class="empty">No accounts.</div>';
  const names = d.accounts.map(a => a.name), sel = $('who');
  const want = ['*', ...names, ''];
  if ([...sel.options].map(o => o.value).join('|') !== want.join('|')) {
    sel.innerHTML = '<option value="*">All Accounts</option>' + names.map(n => `<option>${esc(n)}</option>`).join('') +
                    '<option value="">App Messages</option>';
    sel.value = want.includes(who) ? who : '*'; who = sel.value;
  }
}
function renderStats(d) {
  $('stats').innerHTML = d.stats.map(s => `<div class="stat"><div class="v c-${s.color}">${esc(s.value)}</div>
    <div class="k">${esc(s.label)}</div><div class="s">${esc(s.sub)}</div></div>`).join('');
  $('srows').innerHTML = d.stats_rows.map(r => `<div class="srow"><b class="${r.in_game ? 'good' : 'idle'}">${esc(r.name)}</b>
    <span>Session <i>${esc(r.session)}</i></span><span>Today <i>${esc(r.play)}</i></span>
    <span>Rejoins <i>${r.ok}</i></span><span>Failed <i>${r.fail}</i></span><span>Uptime <i>${esc(r.uptime)}</i></span>
    <span>Last drop <i>${esc(r.last)}</i></span><span>Longest <i>${esc(r.longest)}</i></span><span>Avg recovery <i>${esc(r.rec)}</i></span></div>`).join('');
}

function renderControls(d) {
  control = !!d.control; running = d.running;
  document.body.classList.toggle('control', control);
  $('run').textContent = running ? '■ Stop' : '▶ Start';
  $('run').className = 'btn ' + (running ? 'halt' : 'go');
}
let busy = false;
async function send(cmd, id, label) {
  if (busy) return; busy = true;
  try {
    const r = await fetch('/api/cmd', {method: 'POST', headers: {'X-Key': key, 'Content-Type': 'application/json'},
                                       body: JSON.stringify({cmd, id: id || ''})});
    const d = await r.json().catch(() => ({}));
    toast(r.ok ? label : (d.error || "Didn't work"));
  } catch (e) { toast("Can't reach the PC"); }
  busy = false; tick();
}
const nameOf = id => (accounts.find(a => a.id === id) || {}).name || 'this account';
$('run').onclick = () => running ? (confirm('Stop auto-rejoin?') && send('stop', '', 'Stopping…')) : send('start', '', 'Starting…');
$('rjall').onclick = () => confirm('Rejoin every enabled account?') && send('rejoin_all', '', 'Rejoining all…');
$('clall').onclick = () => confirm('Close ALL Roblox windows?' + (running ? ' Auto-rejoin will be stopped too.' : '')) &&
                           send('close_all', '', 'Closing all…');
$('clr').onclick = () => confirm('Clear all activity logs? This deletes the saved history on the PC too.') &&
                         send('clear_logs', '', 'Logs cleared');
$('accs').onclick = e => {
  if (!control) return;
  const acc = e.target.closest('.acc'); if (!acc) return;
  const id = acc.dataset.id, b = e.target.closest('button[data-cmd]');
  if (!b) { openAcc = openAcc === id ? null : id; renderAccounts({accounts}); return; }
  const cmd = b.dataset.cmd, n = nameOf(id);
  if (cmd === 'close' && !confirm(`Close ${n}'s Roblox window? It'll be disabled so it stays closed.`)) return;
  send(cmd, id, {rejoin: 'Rejoining ' + n, toggle: 'Done', close: 'Closing ' + n}[cmd]);
};

let ticking = false;
async function tick() {
  if (ticking) return;   // one request at a time, or two answers both add the same events
  ticking = true;
  try {
    const r = await fetch(`/api/state?since=${since}&boot=${boot}&cleared=${cleared}`, {headers: {'X-Key': key}, cache: 'no-store'});
    if (r.status === 403) { showMsg('Wrong or missing key. Open the full link from the app (⚙ Settings → Phone view).'); return; }
    if (!r.ok) throw new Error('bad response');
    const d = await r.json();
    if (d.build !== BUILD) { location.reload(); return; }   // the app was updated: load the new page
    failed = 0; $('msg').style.display = 'none';
    $('state').textContent = d.running ? '● LIVE' : '○ Idle';
    $('state').className = 'pill' + (d.running ? ' live' : '');
    $('bartext').textContent = d.bar; $('bar').className = d.running ? 'live' : '';
    renderControls(d);
    renderAccounts(d);
    renderStats(d);
    if (d.reset) { logs = []; renderLog(true); }
    addLogs(d.logs);
    since = d.last; boot = d.boot; cleared = String(d.cleared);
  } catch (e) {
    if (++failed >= 2) showMsg("Can't reach the PC. Is the app open, and is your phone on the same Wi-Fi or on Tailscale?");
  } finally { ticking = false; }
}
function showMsg(t) { $('msg').textContent = t; $('msg').style.display = 'block'; }
if (location.hash === '#stats') document.querySelector('[data-v=stats]').click();
tick(); setInterval(tick, 2000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) tick(); });
</script>
</body></html>
"""


# This copy of the app's code: the phone page reloads itself when it changes (app updated).
try:
    BUILD = APP_VERSION if FROZEN else hashlib.sha1(Path(__file__).read_bytes()).hexdigest()[:12]
except OSError:
    BUILD = APP_VERSION
BOOT = secrets.token_hex(4)  # changes every time the app starts
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")  # not "private" to Python, but Tailscale's


class WebView:
    """Phone view: a live mirror of the app. It reads the very same data the app's own
    screens use (account rows, statistics, activity log), so whatever the app shows, the
    page shows too - and the page reloads itself when the app is updated. If "Allow control
    from phone" is on, it can also start/stop auto-rejoin and rejoin, enable/disable or close
    accounts; the app carries each command out on its own thread, like a button click.
    Never sends cookies or private server links, and can't change accounts or settings."""

    COMMANDS = {"start", "stop", "rejoin_all", "close_all", "clear_logs", "rejoin", "toggle", "close"}
    NEEDS_ACCOUNT = {"rejoin", "toggle", "close"}

    def __init__(self, app, port, key):
        self.app, self.port, self.key = app, port, key
        self.server = None

    def url(self, host=None):
        return f"http://{host or lan_ip()}:{self.port}/?key={self.key}"

    def tailscale_url(self):
        ip = tailscale_ip()
        return self.url(ip) if ip else None

    def state(self, since, boot, cleared=""):
        app = self.app
        accounts = []
        for a in app.snapshot_accounts():
            status = app.row_status(a)
            accounts.append({
                "id": a["id"], "name": app.shown_name(a["name"]), "enabled": a["enabled"],
                "game": app.game_server_label(a), "tag": status_tag(status),
                "runtime": app.runtime_text(a["id"]), "pid": app.shown_pid(a["id"]) or None,
                "presence": app.presence.get(a["id"], "offline")})
        summary, per_account = app.stats_summary()
        entries = list(app.activity.entries)
        # first load, the app restarted or the log was cleared: send the recent history again
        fresh = boot != BOOT or cleared != str(app.activity.cleared)
        new = entries[-300:] if fresh else [e for e in entries if e["id"] > since]
        logs = [{"id": e["id"], "t": e["t"], "day": time.strftime("%A %d %B", time.localtime(e["t"])),
                 "time": time.strftime("%H:%M:%S", time.localtime(e["t"])), "lv": e["lv"],
                 "label": LOG_LEVELS.get(e["lv"], LOG_LEVELS["info"])[0],
                 "name": app.shown_name(e["n"]) or "", "m": e["m"]} for e in new]
        return {"build": BUILD, "boot": BOOT, "reset": fresh, "running": app.engine is not None,
                "control": app.cfg["web"].get("control", False), "cleared": app.activity.cleared,
                "bar": app.bar.cget("text"), "accounts": accounts,
                "stats": [{"key": k, "label": label, "color": c, "value": summary[k][0], "sub": summary[k][1]}
                          for k, label, c in app.STATS_LABELS],
                "stats_rows": per_account, "logs": logs,
                "last": entries[-1]["id"] if entries else 0}

    def start(self):
        view = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # keep quiet (pythonw has no console anyway)
                pass

            def send(self, code, body, ctype):
                data = body if isinstance(body, bytes) else body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def allowed_client(self):
                """Only this PC, home networks and Tailscale - never the open internet
                (a port-forward, UPnP or a PC with a public IP would otherwise expose it)."""
                try:
                    ip = ipaddress.ip_address(self.client_address[0])
                except ValueError:
                    return False
                if ip.is_loopback or ip.is_private or ip.is_link_local or ip in TAILSCALE_NET:
                    return True
                self.send(403, '{"error":"not allowed from this network"}', "application/json")
                return False

            def do_GET(self):
                if not self.allowed_client():
                    return
                u = urlparse(self.path)
                if u.path == "/":
                    self.send(200, WEB_PAGE.replace("__BUILD__", BUILD), "text/html; charset=utf-8")
                elif u.path == "/icon.png" and APP_LOGO.exists():  # the app logo, nothing private
                    self.send(200, APP_LOGO.read_bytes(), "image/png")
                elif u.path == "/api/state":
                    if not hmac.compare_digest(self.headers.get("X-Key", ""), view.key):
                        self.send(403, '{"error":"bad key"}', "application/json")
                        return
                    qs = parse_qs(u.query)
                    try:
                        since = int(qs.get("since", ["0"])[0])
                    except ValueError:
                        since = 0
                    try:
                        body = json.dumps(view.state(since, qs.get("boot", [""])[0], qs.get("cleared", [""])[0]))
                    except Exception:  # never kill the page over one bad read (no details: paths)
                        self.send(500, '{"error":"the app couldn\'t read its state"}', "application/json")
                        return
                    self.send(200, body, "application/json")
                else:
                    self.send(404, "not found", "text/plain")

            def do_POST(self):
                if not self.allowed_client():
                    return
                if urlparse(self.path).path != "/api/cmd":
                    self.send(404, "not found", "text/plain")
                    return
                if not hmac.compare_digest(self.headers.get("X-Key", ""), view.key):
                    self.send(403, '{"error":"bad key"}', "application/json")
                    return
                if not view.app.cfg["web"].get("control", False):
                    self.send(403, '{"error":"Control from phone is turned off in the app."}', "application/json")
                    return
                try:
                    n = min(int(self.headers.get("Content-Length", "0")), 4096)
                    req = json.loads(self.rfile.read(n) or b"{}")
                    cmd, acc_id = str(req.get("cmd", "")), str(req.get("id", ""))
                except (ValueError, TypeError, AttributeError):
                    self.send(400, '{"error":"bad request"}', "application/json")
                    return
                if cmd not in view.COMMANDS:
                    self.send(400, '{"error":"unknown command"}', "application/json")
                    return
                if cmd in view.NEEDS_ACCOUNT and not any(
                        a["id"] == acc_id for a in view.app.snapshot_accounts()):
                    self.send(404, '{"error":"no such account"}', "application/json")
                    return
                view.app.post("web_cmd", cmd, acc_id)  # done on the app's own thread
                self.send(200, '{"ok":true}', "application/json")

        self.server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        if self.server:
            self.server.shutdown()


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
    """Background worker: launches accounts and keeps them in game."""

    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.stop_evt = threading.Event()
        self.cmds = queue.Queue()
        self.state = {}
        self.others = {}  # pid -> log scan state for windows not tied to an account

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
            except Exception:
                return None
        return st["uid"]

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

    def pick_launched(self, acc, st, before, deadline):
        """The process that ended up running this launch's game, or None.

        Roblox often hands the launch to its tray process: the process we started is a
        stub that hands off and exits, sometimes only after several seconds. So take the
        new process that opens a game window (and, once its log says who it is, is logged
        into this account). A new process without a game window is only accepted if it is
        still the only one after STUB_GRACE_SEC (e.g. the window class couldn't be read)."""
        uid = st.get("uid")
        first_seen = {}  # pid -> when it showed up
        while time.time() < deadline and not self.stop_evt.is_set():
            now = time.time()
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
                    return pid
                continue
            settled = [p["pid"] for p in procs if now - first_seen[p["pid"]] >= self.STUB_GRACE_SEC
                       and (not uid or window_userid(p["pid"]) in (None, uid))]
            if settled:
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
        try:
            raw = Path(st["log_path"]).read_bytes()
        except OSError:
            return 0
        found = list(re.finditer(rb"\buserid:%d\b" % st["uid"], raw, re.IGNORECASE))
        return found[-1].start() if found else 0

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
                info = self.others[pid] = {"path": path, "pos": 0, "dc": -1, "join": -1, "uid": None}
            try:
                with open(info["path"], "rb") as f:
                    f.seek(info["pos"])
                    chunk = f.read()
            except OSError:
                continue
            base, info["pos"] = info["pos"], info["pos"] + len(chunk)
            text = chunk.decode("utf-8", "ignore")
            uid = last_userid(text)
            if uid:
                info["uid"] = uid  # latest login (a tray process can switch account)
            for m in IN_GAME_RE.finditer(text):
                info["join"] = base + m.start()
            for p in patterns:
                for m in p.finditer(text):
                    info["dc"] = max(info["dc"], base + m.start())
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

    # -- main loop
    def run(self):
        self.log("Auto-rejoin started.", level="info")
        next_heartbeat = time.time() + HEARTBEAT_SEC
        try:
            self.adopt_existing()
        except Exception as e:
            self.log(f"Couldn't check already-open windows: {e}")
        while not self.stop_evt.is_set():
            self.handle_cmds()
            for acc in self.app.snapshot_accounts():
                if self.stop_evt.is_set():
                    break
                self.handle_cmds()
                if acc["enabled"]:
                    self.check(acc)
            if not self.stop_evt.is_set():
                try:
                    self.close_dead_windows()
                except Exception as e:
                    self.log(f"Couldn't check for disconnected windows: {e}")
            if time.time() >= next_heartbeat and not self.stop_evt.is_set():
                next_heartbeat = time.time() + HEARTBEAT_SEC
                self.heartbeat()
            self.wait(self.settings()["check_interval_sec"])
        self.log("Auto-rejoin stopped. Open Roblox windows were left running.", level="info")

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
        windows = {}  # user id -> (pid, log path, log text, log size in bytes)
        for pid in pids:
            path = find_log_for_pid(pid)
            if not path:
                continue
            try:
                raw = path.read_bytes()
            except OSError:
                continue
            text = raw.decode("utf-8", "ignore")
            uid = last_userid(text)
            if uid:
                if uid in windows and uid in managed:  # two windows on one of our accounts:
                    kill(windows[uid][0])                # keep one, close the other
                windows[uid] = (pid, path, text, len(raw))
        patterns = self.app.patterns()

        for acc in self.app.snapshot_accounts():
            if not acc["enabled"] or self.stop_evt.is_set():
                continue
            st = self.st(acc["id"])
            uid = self.account_uid(acc, st)
            if not uid or uid not in windows:
                continue
            pid, path, text, size = windows.pop(uid)
            join, dc, home, _ = log_marks(text, patterns)
            if join >= 0 and join > max(dc, home):
                st.update(pid=pid, log_path=path, log_pos=size,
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

    def check(self, acc):
        st = self.st(acc["id"])
        if st["force"]:
            st["force"] = False
            if is_alive(st["pid"]):
                kill(st["pid"])
                self.wait(2)
            self.launch(acc, st, "Rejoin requested")
            return

        if time.time() < st["next_try"]:
            return

        if not is_alive(st["pid"]):
            # Roblox often hands a launch to another process (its tray process), and the
            # one we picked was only the hand-off stub. If the account's game is running
            # in another window, follow that one instead of killing it as a "duplicate".
            moved = self.find_account_window(acc, st) if st["pid"] else None
            if moved:
                st.update(pid=moved, log_path=find_log_for_pid(moved), hung=0)
                st["log_pos"] = self.launch_log_start(st)
                self.status(acc["id"], "Running", pid=moved)
                return
            self.launch(acc, st, "Window closed or crashed" if st["pid"] else None)
            return

        if not st["log_path"]:
            st["log_path"] = find_log_for_pid(st["pid"])
        text = self.read_new_log(st)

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
        if (st["log_path"] and not st["in_game"]
                and time.time() - st["launched_at"] > self.settings()["join_timeout_sec"]):
            self.restart(acc, st, "Never got into the game")
            return

        join, dc, _, dc_text = log_marks(text, self.app.patterns())
        if dc > join:
            kill(st["pid"])
            self.wait(2)
            self.launch(acc, st, f"Disconnected ({dc_text})")
            return

        if window_hung(st["pid"]):
            st["hung"] += 1
            if st["hung"] == 1:
                self.log("Stopped responding - watching it.", acc["name"], "warning")
            if st["hung"] >= HUNG_CHECKS_BEFORE_REJOIN:
                kill(st["pid"])
                self.wait(2)
                self.launch(acc, st, "Window frozen (Not Responding)")
                return
            self.status(acc["id"], "Window not responding - watching")
        elif st["hung"]:
            st["hung"] = 0
            self.status(acc["id"], "Running")

    def restart(self, acc, st, reason):
        """Close this account's Roblox window and join again."""
        kill(st["pid"])
        self.wait(2)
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
        return raw.decode("utf-8", "ignore")

    def retry_later(self, acc, st, why):
        if st["down"]:
            self.app.post("stat", "fail", acc["id"], None)
            st["awaiting"] = False
        st["fails"] += 1
        delay = min(60 * st["fails"], 600)
        st["next_try"] = time.time() + delay
        self.status(acc["id"], f"{why} - retrying in {delay}s", pid=None)
        self.log(f"{why}.", acc["name"], "error")
        self.log(f"Retrying in {fmt_dur(delay, seconds=True)}.", acc["name"], "retry")

    def launch(self, acc, st, reason=None):
        s = self.settings()
        if reason and reason != "Rejoin requested":
            if st["awaiting"]:  # the last rejoin didn't get it back in game
                self.app.post("stat", "fail", acc["id"], None)
                st["awaiting"] = False
            elif not st["down"]:
                st["down"], st["down_at"] = True, time.time()
                self.app.post("stat", "down", acc["id"], st["pid"])
        if reason:
            level = ("info" if reason == "Rejoin requested" else
                     "warning" if reason.startswith(("Sitting", "Never")) else "error")
            self.log(f"{reason}.", acc["name"], level)
            self.log("Rejoining...", acc["name"], "retry")
        st.update(pid=None, log_path=None, log_pos=0, hung=0, in_game=False,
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

        self.status(acc["id"], "Launching...", pid=None)
        self.log("Launching...", acc["name"], "info")
        started = time.time()
        self.close_duplicates(acc, st)
        try:
            ticket = get_auth_ticket(acc["cookie"])
        except Exception as e:
            self.retry_later(acc, st, "Cookie expired" if "expired" in str(e) else f"Launch failed: {e}")
            return

        before = roblox_pids()
        folder, note = launch_roblox(build_launch_uri(ticket, acc["place_id"], acc.get("link_code", "")), s)
        if note:
            self.log(f"Launching {note}.", acc["name"], "info")
        if acc.get("fullscreen") and st["uid"]:
            fullscreen_when_ready(st["uid"])

        # Roblox often hands the launch to its tray process: the process we started exits
        # straight away and the game shows up in the tray process instead. So only accept
        # a process that's still alive a few seconds later.
        st["pid"] = self.pick_launched(acc, st, before, time.time() + s["launch_timeout_sec"])

        if not st["pid"]:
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
        if folder:
            # an already running Roblox (e.g. its tray process) can take the launch over
            try:
                if not Path(psutil.Process(st["pid"]).exe()).is_relative_to(folder):
                    self.log("Roblox handed this launch to a window on another version, so it may "
                             "be on the newest one. Close every Roblox window to fix it.",
                             acc["name"], "warning")
            except (psutil.Error, ValueError):
                pass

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
        self.last_pid = {}  # account id -> window pid last posted
        self.killed = {}    # user id -> when its window here was killed
        KILL_WAKE.append(self.wake)

    def run(self):
        while not self.stop_evt.is_set():
            try:
                self.scan()
            except Exception:
                pass  # never let a hiccup kill the dots
            self.wake.wait(PRESENCE_EVERY_SEC)
            self.wake.clear()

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
        pids = [p for p in roblox_pids() if p not in KILLED_PIDS]  # may linger a moment after kill
        for pid in list(self.windows):
            if pid not in pids:
                uid = self.windows.pop(pid)["uid"]
                if pid in KILLED_PIDS and uid is not None:
                    self.killed[uid] = KILLED_PIDS[pid]
        patterns = self.app.patterns()
        result = {}
        uid_pid = {}
        for pid in pids:
            info = self.windows.get(pid)
            if not info:
                path = find_log_for_pid(pid)
                if not path:
                    continue
                info = self.windows[pid] = {"path": path, "pos": 0, "uid": None,
                                            "join": -1, "dc": -1, "home": -1}
            try:
                with open(info["path"], "rb") as f:
                    f.seek(info["pos"])
                    chunk = f.read()
            except OSError:
                continue
            base, info["pos"] = info["pos"], info["pos"] + len(chunk)
            text = chunk.decode("utf-8", "ignore")
            uid = last_userid(text)
            if uid:
                info["uid"] = uid  # latest login (a tray process can switch account)
            for m in IN_GAME_RE.finditer(text):
                info["join"] = base + m.start()
            for m in STAGE_RE.finditer(text):
                if m.group(1) in APP_HOME_STAGES:
                    info["home"] = base + m.start()
            for p in patterns:
                for m in p.finditer(text):
                    info["dc"] = max(info["dc"], base + m.start())
            if info["uid"] is not None:
                in_game = info["join"] > max(info["dc"], info["home"])
                if in_game or not result.get(info["uid"]):
                    uid_pid[info["uid"]] = pid
                result[info["uid"]] = result.get(info["uid"], False) or in_game
        self.uid_pid = uid_pid
        return result

    def scan(self):
        local = self.local_windows()
        now = time.time()
        later = []  # accounts that need the (slow) presence API: done after the local ones
        for acc in self.app.snapshot_accounts():
            if self.stop_evt.is_set():
                return
            uid = self.uid_for(acc["cookie"])
            real = self.names.get(acc["cookie"])
            if real and acc["name"] != real:
                self.app.post("rename", acc["id"], real)  # always show the Roblox username
            if uid in local:
                self.killed.pop(uid, None)  # has a window again
            if uid is None:
                self.publish(acc, uid, "offline")
            elif local.get(uid):
                self.publish(acc, uid, "game")
            elif now - self.killed.get(uid, 0) < KILL_GRACE_SEC and uid not in local:
                self.publish(acc, uid, "offline")  # we just closed it: don't wait for Roblox
                later.append((acc, uid))           # ...but drop the grace once Roblox agrees
            else:
                later.append((acc, uid))
        for acc, uid in later:
            if self.stop_evt.is_set():
                return
            try:
                kind = get_presence(acc["cookie"], uid)
                state = {1: "online", 2: "game", 3: "online"}.get(kind, "offline")  # Studio counts as online
            except Exception:
                # API down / rate limited: keep the last dot rather than blink it off
                state = self.last.get(acc["id"], "online" if uid in local else "offline")
            if uid in self.killed:
                if state == "offline":
                    self.killed.pop(uid, None)
                continue  # still in the grace window: stays offline
            if state == "offline" and uid in local:
                state = "online"  # window open here but not in a game (yet)
            self.publish(acc, uid, state)
        # every check: Roblox leaves a tray process behind on many launches, so they'd
        # pile up again otherwise
        try:
            n = clear_roblox_tray()
            if n:
                self.app.post("log", f"Cleared {n} leftover Roblox tray process(es) "
                                     f"from the system tray.", None)
        except Exception:
            pass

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


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT), ("rcWork", _RECT),
                ("dwFlags", ctypes.c_ulong)]


def make_fullscreen(hwnd):
    """Fill the screen as a normal window: maximized, keeping the title bar and border,
    with the taskbar still showing (not exclusive/borderless full screen)."""
    u32 = ctypes.windll.user32
    h = ctypes.c_void_p(hwnd)
    if not u32.IsZoomed(h):
        u32.ShowWindow(h, 3)  # SW_MAXIMIZE


def fullscreen_when_ready(uid, timeout=180):
    """In the background: wait for this account's game window to be in a game, then
    maximize it. (Doing it earlier gets undone when Roblox sizes its window.)"""
    def run():
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(2)
            for hwnd, pid in game_windows():
                path = find_log_for_pid(pid)
                if not path:
                    continue
                try:
                    text = path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if last_userid(text) != uid:
                    continue
                stages = STAGE_RE.findall(text)
                if stages and stages[-1] == "UGCGame":
                    make_fullscreen(hwnd)
                    time.sleep(3)  # once more, in case Roblox resized it while loading
                    if ctypes.windll.user32.IsWindow(ctypes.c_void_p(hwnd)):
                        make_fullscreen(hwnd)
                    return

    threading.Thread(target=run, daemon=True).start()


def quick_launch(acc, settings):
    """Launch this account into its game, nothing else (used by Launch Selected when
    auto-rejoin is off). First closes any Roblox window already logged into it: two
    windows on one account keep kicking each other. Returns the version note for the log."""
    if not acc.get("place_id"):
        raise RuntimeError("no game set (Edit the account to add one)")
    uid = int(get_user(acc["cookie"])["id"])
    old = [pid for pid in roblox_pids() if window_userid(pid) == uid]
    for pid in old:
        kill(pid)
    if old:
        time.sleep(2)
    ticket = get_auth_ticket(acc["cookie"])
    _, note = launch_roblox(build_launch_uri(ticket, acc["place_id"], acc.get("link_code", "")), settings)
    if acc.get("fullscreen"):
        fullscreen_when_ready(uid)
    return note


# ==================================================================== dialogs
class GameFrame(ttk.Frame):
    """The Game section of the account window, laid out like Settings: a titled row with
    the Public / Private choice on the right, then the boxes."""

    def __init__(self, master, place_id=None, link_code=""):
        super().__init__(master)
        self.columnconfigure(0, weight=1)
        self.mode = tk.StringVar(value="private" if link_code else "public")
        ttk.Label(self, text="🎮  Game").grid(row=0, column=0, sticky="w")
        pick = ttk.Frame(self)
        pick.grid(row=0, column=1, sticky="e", padx=(px(16), 0))
        ttk.Radiobutton(pick, text="Public Game", variable=self.mode, value="public",
                        command=self._sync).pack(side="left")
        ttk.Radiobutton(pick, text="Private Server", variable=self.mode, value="private",
                        command=self._sync).pack(side="left", padx=(px(12), 0))
        ttk.Label(self, text="Where this account joins every time it launches.", foreground=FG_DIM,
                  font=(FONT, 8)).grid(row=1, column=0, columnspan=2, sticky="w")

        ttk.Label(self, text="Place ID or Game Link", foreground=FG_DIM).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(px(10), px(2)))
        self.place = ttk.Entry(self, width=64)
        self.place.grid(row=3, column=0, columnspan=2, sticky="ew", ipady=px(2))
        if place_id:
            self.place.insert(0, str(place_id))

        self.priv_lbl = ttk.Label(self, text="Private Server Link (or link code)", foreground=FG_DIM)
        self.priv_lbl.grid(row=4, column=0, columnspan=2, sticky="w", pady=(px(10), px(2)))
        self.priv = ttk.Entry(self, width=64)
        self.priv.grid(row=5, column=0, columnspan=2, sticky="ew", ipady=px(2))
        if link_code:
            self.priv.insert(0, link_code)
        self.hint = ttk.Label(self, foreground=FG_DIM, font=(FONT, 8),
                              text="Paste the whole private server link. The place ID fills in from it.")
        self.hint.grid(row=6, column=0, columnspan=2, sticky="w", pady=(px(2), px(0)))
        self._sync()

    def _sync(self):
        private = self.mode.get() == "private"
        self.priv.configure(state="normal" if private else "disabled")
        self.hint.configure(text=("Paste the whole private server link. The place ID fills in from it."
                                  if private else "e.g. 2753915549 or https://www.roblox.com/games/2753915549/..."))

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
            raise ValueError("Couldn't get the place ID from that. Type it in the Place ID box too.")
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

        def hint(r, text):
            ttk.Label(body, text=text, foreground=FG_DIM, font=(FONT, 8)).grid(
                row=r, column=0, columnspan=2, sticky="w")

        # the name is always the account's Roblox username (read from the cookie)
        self.old_name = acc.get("name", "")
        ttk.Label(body, text="👤  Username").grid(row=0, column=0, sticky="w")
        self.name = ttk.Label(body, text=self.old_name or "(filled in from the cookie)",
                              foreground=FG if self.old_name else FG_DIM)
        self.name.grid(row=0, column=1, sticky="e", padx=(px(16), 0))
        hint(1, "Always the Roblox username, read from the cookie.")

        ttk.Label(body, text="🍪  Cookie").grid(row=2, column=0, sticky="w", pady=(px(14), 0))
        tools = ttk.Frame(body)
        tools.grid(row=2, column=1, sticky="e", padx=(px(16), 0), pady=(px(14), 0))
        self.show = tk.BooleanVar()
        ttk.Checkbutton(tools, text="Show", variable=self.show,
                        command=lambda: self.cookie.configure(show="" if self.show.get() else "•")).pack(side="left")
        ttk.Button(tools, text="Check Cookie", command=self.check).pack(side="left", padx=(px(8), 0))
        hint(3, "The account's .ROBLOSECURITY cookie.")
        self.cookie = ttk.Entry(body, width=60, show="•")
        self.cookie.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(px(6), 0), ipady=px(2))
        self.cookie.insert(0, acc.get("cookie", ""))

        self.enabled = tk.BooleanVar(value=acc.get("enabled", True))
        ttk.Checkbutton(body, text="⏻  Enabled", variable=self.enabled).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(px(14), 0))
        hint(6, "Auto-rejoin keeps enabled accounts in game.")
        self.fullscreen = tk.BooleanVar(value=acc.get("fullscreen", False))
        ttk.Checkbutton(body, text="⛶  Launch Maximized", variable=self.fullscreen).grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(px(10), 0))
        hint(8, "Its Roblox window fills the screen.")

        self.game = GameFrame(body, acc.get("place_id"), acc.get("link_code", ""))
        self.game.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(px(16), 0))

        btns = ttk.Frame(body)
        btns.grid(row=10, column=0, columnspan=2, sticky="e", pady=(px(18), px(0)))
        ttk.Button(btns, text="Save", command=self.save).pack(side="left")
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
                       "link_code": code, "enabled": self.enabled.get(),
                       "fullscreen": self.fullscreen.get()}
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
        self.next_btn = ttk.Button(nav, text="Next  →", style="Accent.TButton", command=self.next)
        self.next_btn.pack(side="right")
        self.back_btn = ttk.Button(nav, text="←  Back", command=self.back)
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
                       font=(FONT, size, "bold") if bold else (FONT, size),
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
            self.next_btn.configure(text="Finish  ✓")
        elif self.page == 1 and not self.app.snapshot_accounts():
            self.next_btn.configure(text="Skip For Now  →")
        else:
            self.next_btn.configure(text="Next  →" if self.page else "Get Started  →")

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
                   "account's game as you add it. You can add more later with ＋ Add.",
                   10, FG_DIM, pady=(px(4), px(14)))
        btns = tk.Frame(self.content, bg=BG)
        btns.pack(fill="x")
        ttk.Button(btns, text="🌐  Log In With Browser", style="Accent.TButton",
                   command=self.app.add_via_browser).pack(side="left")
        ttk.Button(btns, text="🍪  Add With Cookie", command=self.add_cookie).pack(side="left", padx=(px(8), 0))
        self.label("ADDED SO FAR", 9, ACCENT_HOVER, bold=True, pady=(px(18), px(4)))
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
            self.next_btn.configure(text="Next  →")
        self.after(700, self.refresh_added)

    def page_options(self):
        self.label("A Few Options", 16, bold=True)
        self.label("You can change these any time in ⚙ Settings.", 10, FG_DIM, pady=(px(4), px(4)))
        self.check("🖥  Start With Windows", "Opens NeverIdle (minimized) when you log in to Windows.",
                   startup_enabled, lambda: self.app.set_startup(not startup_enabled()))
        self.check("▶  Start Rejoining When NeverIdle Opens",
                   "Presses start for you, so it keeps going on its own after a restart.",
                   lambda: self.app.cfg["settings"].get("auto_start", False), self.app.flip_auto_start)
        self.check("📱  Phone View", "See and control NeverIdle from your phone. The link is in ⚙ Settings.",
                   lambda: bool(self.app.cfg["web"].get("enabled")),
                   lambda: self.app.set_phone_view(not self.app.cfg["web"].get("enabled")))

    def page_done(self):
        self.label("You're All Set 🎉", 18, bold=True)
        self.label("Here's the short version:", 10, FG_DIM, pady=(px(4), px(14)))
        for line in ("▶  Start keeps every enabled account in game, rejoining whenever one drops.",
                     "☠  Kill closes the accounts you select (select all, then kill, closes every window).",
                     "📊  The chart button shows uptime, rejoins and recovery times.",
                     "⚙  Settings has the phone link, timings, startup options and this wizard."):
            self.label(line, 10, pady=(0, px(8)))
        if not self.app.snapshot_accounts():
            self.label("No accounts yet - add them any time with ＋ Add.", 10, YELLOW, pady=(px(8), 0))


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
        if APP_ICON.exists():
            try:
                self.iconbitmap(default=str(APP_ICON))  # every window gets the app logo
                self.iconbitmap(str(APP_ICON))
            except tk.TclError:
                pass
        apply_theme(self)
        if self.cfg["rounded"] and _PILImage:
            apply_bubbly(self)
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
        self.log_query = ""
        self.log_account = None      # raw account name to show, or None for all
        self.log_view = []           # displayed line n (1-based) -> entry (None = day header)
        self.build_ui()
        self.refresh_tree()
        self.set_running(False)
        self.after(200, self.drain)
        self.after(15000, self.tick_runtimes)
        self.after(5000, self.tick_stats)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.start_web()
        self.watcher = PresenceWatcher(self)
        self.watcher.start()
        threading.Thread(target=self.keep_roblox_versions, daemon=True).start()

        # show the window only now, fully built and at its real size (no blank flash)
        self.update_idletasks()
        dark_titlebar(self)
        taskbar_identity(self)
        self.deiconify()
        if self.cfg["window"].get("zoomed"):
            self.state("zoomed")

        if not grab_singleton_mutex():
            self.write_log("WARNING: Roblox was already open when this app started. Close every Roblox "
                           "window and reopen this app, or Roblox will only allow one window.")
        else:
            self.write_log("Ready. Add your accounts, then press start.")

        self.wizard = None
        if not self.cfg.get("onboarded"):
            if self.cfg["accounts"]:  # set up before the wizard existed: nothing to walk through
                self.cfg["onboarded"] = True
                self.persist()
            else:
                self.after(300, self.open_wizard)
        if self.cfg["settings"].get("auto_start") and any(a["enabled"] for a in self.cfg["accounts"]):
            self.after(2500, self.auto_start)
        self.after(4000, self.check_for_update)

    # ---------------------------------------------------------------- layout
    def build_ui(self):

        top = ttk.Frame(self, padding=(px(14), px(8), px(14), px(0)))
        top.pack(fill="x")
        self.add_btn = ttk.Button(top, text="＋  Add  ▾", command=self.show_add_menu)
        self.add_btn.pack(side="left")
        self.add_menu = DarkMenu(self)
        self.add_menu.add_command(label="🍪  Add With Cookie", command=self.add)
        self.add_menu.add_command(label="🌐  Log In With Browser", command=self.add_via_browser)
        gap = (px(6), 0)  # same space between every toolbar item
        for text, cmd in [("✎  Edit", self.edit), ("✕  Remove", self.remove),
                          ("⏻  On / Off", self.toggle), ("🌐  Browser", self.open_browser),
                          ("☑  Select All", self.select_all),
                          ("⟳  Launch Selected", self.rejoin_selected)]:
            ttk.Button(top, text=text, command=cmd).pack(side="left", padx=gap)
        self.hide_names = tk.BooleanVar(value=self.cfg["hide_usernames"])
        # drawn checkbox (full size on any DPI, real checkmark like Account Manager)
        hide = tk.Label(top, text="  Hide Usernames", font=(FONT, 9), bg=BG, fg=FG, compound="left",
                        image=self.box_on if self.hide_names.get() else self.box_off, cursor="hand2")
        hide.pack(side="left", padx=(px(12), 0))

        def flip_hide(_e=None):
            self.hide_names.set(not self.hide_names.get())
            hide.configure(image=self.box_on if self.hide_names.get() else self.box_off)
            self.toggle_hide_names()

        hide.bind("<Button-1>", flip_hide)

        self.stop_btn = ttk.Button(top, text="■  Stop", command=self.stop, state="disabled",
                                   style="Danger.TButton")
        # packed "before" the left buttons so Start/Stop always get their space first
        self.stop_btn.pack(side="right", before=self.add_btn)
        self.start_btn = ttk.Button(top, text="▶  Start", command=self.start, style="Accent.TButton")
        self.start_btn.pack(side="right", padx=(0, px(6)), before=self.add_btn)
        self.kill_btn = ttk.Button(top, text="☠  Kill", command=self.kill_selected, style="Danger.TButton")
        self.kill_btn.pack(side="right", padx=(0, px(6)), before=self.add_btn)

        # footer goes in first so it stays visible when the window is small
        foot = tk.Frame(self, bg=BG)
        foot.pack(side="bottom", fill="x", padx=px(14), pady=(px(0), px(8)))
        self.dot = tk.Label(foot, text="●", bg=BG, fg=FG_DIM, font=(FONT, 11))
        self.dot.pack(side="left")
        self.bar = tk.Label(foot, text="Idle", bg=BG, fg=FG_DIM, font=(FONT, 9), anchor="w")
        self.bar.pack(side="left", padx=(px(4), px(0)))
        # settings live behind the gear (bottom right)
        self.bubbly_var = tk.BooleanVar(value=self.cfg["rounded"])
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
        self.foot = foot  # the "update available" button goes here when there is one
        self.pulse_on = False

        # activity log card
        log_outer, log_card = make_card(self)
        log_outer.pack(side="bottom", fill="x", padx=px(14), pady=(px(0), px(10)))
        self.build_log_panel(log_card)

        # accounts card
        cols = ("on", "name", "game", "server", "status", "runtime", "pid")
        card_outer, card = make_card(self)
        card_outer.pack(fill="both", expand=True, padx=px(14), pady=px(8))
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
            self.tree.column(c, width=px(w), anchor=anchor, stretch=(c == "game"))
        # Username first, then the on/off tick. Server is shown inside the Game column;
        # Status is kept in the data (the row colour still follows it) but not shown
        self.tree.configure(displaycolumns=("name", "on", "game", "runtime", "pid"))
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
        self.dot_tree.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>",
                       lambda e: self.dot_tree.selection_set(
                           [r for r in self.tree.selection() if self.dot_tree.exists(r)]), add="+")
        # Tk's own column stretching can leave a few pixels empty at the right end of the
        # header bar (a dark notch before Online): let Game take up exactly what's left
        def fill_width(e):
            others = sum(self.tree.column(c, "width") for c in self.tree["displaycolumns"] if c != "game")
            want = max(self.tree.column("game", "minwidth"), e.width - others)
            if self.tree.column("game", "width") != want:
                self.tree.column("game", width=want)
        self.tree.bind("<Configure>", fill_width, add="+")
        self.dot_tree.bind("<ButtonPress-1>", self.dot_click)
        self.dot_tree.bind("<Double-1>", lambda e: (self.edit(), "break")[1])
        self.tree.bind("<Double-1>", lambda e: self.edit())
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

    def dot_click(self, e):
        """A click in the Online column selects that account in the main list."""
        row = self.dot_tree.identify_row(e.y)
        if row and self.tree.exists(row):
            if e.state & 0x0004:  # Ctrl: add/remove it
                self.tree.selection_toggle(row)
            else:
                self.tree.selection_set(row)
            self.tree.focus(row)
            self.tree.focus_set()
        return "break"

    # ------------------------------------------------------------ reordering
    def drag_start(self, e):
        row = self.tree.identify_row(e.y)
        modifier = e.state & 0x0005  # Shift / Ctrl clicks are for selecting
        if row and not modifier and self.tree.identify_region(e.x, e.y) == "cell":
            self.drag = {"row": row, "moved": False}
        else:
            self.drag = None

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
        try:
            while True:
                ev = self.events.get_nowait()
                if ev[0] == "status":
                    _, acc_id, text, pid = ev
                    if not self.engine:
                        continue  # auto-rejoin is off: statuses stay Idle
                    self.status_text[acc_id] = text
                    if pid != "keep":
                        self.pids[acc_id] = pid
                    self.update_row(acc_id)
                elif ev[0] == "log":
                    self.write_log(ev[1], ev[2], ev[3] if len(ev) > 3 else None)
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
                    # opens a dialog: run it outside this loop so events keep flowing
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
                elif ev[0] == "web_cmd":
                    self.web_command(ev[1], ev[2])
                elif ev[0] == "window":
                    _, acc_id, pid = ev
                    self.win_pid[acc_id] = pid
                    self.update_runtime(acc_id)
                    if self.tree.exists(acc_id):
                        self.tree.set(acc_id, "pid", self.shown_pid(acc_id) or "")
                elif ev[0] == "presence":
                    _, acc_id, state = ev
                    self.presence[acc_id] = state
                    if self.dot_tree.exists(acc_id):
                        self.dot_tree.item(acc_id, image=self.dots[state])
        except queue.Empty:
            pass
        if self.engine and not self.engine.is_alive():
            self.engine = None
            self.set_running(False)
            self.reset_statuses()
        self.after(200, self.drain)

    # ------------------------------------------------------------------- view
    def shown_name(self, name):
        """The name to show on screen: 'Account 3' instead of the username when hidden."""
        if not name or not self.cfg.get("hide_usernames"):
            return name
        for i, a in enumerate(self.snapshot_accounts()):
            if a["name"] == name:
                return f"Account {i + 1}"
        return "Account"

    def toggle_hide_names(self):
        with self.lock:
            self.cfg["hide_usernames"] = self.hide_names.get()
        self.persist()  # redraws the list
        self.render_log()

    # ------------------------------------------------------------ activity log
    LOG_FONT = ("Cascadia Mono", 9)

    def build_log_panel(self, card):
        hdr = tk.Frame(card, bg=CARD)
        hdr.pack(fill="x", padx=px(12), pady=(px(6), px(2)))
        self.log_arrow = tk.Label(hdr, text="▾", bg=CARD, fg="#8a8a8a", font=(FONT, 10, "bold"),
                                  cursor="hand2")
        self.log_arrow.pack(side="left")
        title = tk.Label(hdr, text="✦ ACTIVITY", bg=CARD, fg="#8a8a8a", font=(FONT, 9, "bold"),
                         cursor="hand2")
        title.pack(side="left", padx=(px(4), 0))
        self.log_count = tk.Label(hdr, text="", bg=CARD, fg="#8a8a8a", font=(FONT, 8))
        self.log_count.pack(side="left", padx=(px(8), 0))
        for w in (self.log_arrow, title):
            w.bind("<Button-1>", lambda e: self.toggle_log_panel())

        tools = self.log_tools = tk.Frame(hdr, bg=CARD)
        tools.pack(side="right")
        # search box with a placeholder
        sw = tk.Frame(tools, bg=FIELD, highlightthickness=1, highlightbackground=BORDER,
                      highlightcolor=ACCENT)
        sw.pack(side="left", padx=(0, px(8)))
        tk.Label(sw, text="🔍", bg=FIELD, fg=FG_DIM, font=(FONT, 8)).pack(side="left", padx=(px(6), 0))
        self.log_search = tk.Entry(sw, bg=FIELD, fg=FG, insertbackground=FG, relief="flat", bd=0,
                                   font=(FONT, 9), width=22)
        self.log_search.pack(side="left", padx=(px(4), px(6)), pady=px(3))
        hint = tk.Label(sw, text="Search Events…", bg=FIELD, fg="#8a8a8a", font=(FONT, 9))

        def placeholder(_e=None):
            if self.log_search.get() or self.log_search == self.focus_get():
                hint.place_forget()
            else:
                hint.place(in_=self.log_search, x=0, rely=0.5, anchor="w")

        hint.bind("<Button-1>", lambda e: self.log_search.focus_set())
        self.log_search.bind("<FocusIn>", placeholder)
        self.log_search.bind("<FocusOut>", placeholder)
        self._search_job = None

        def searched(_e=None):
            placeholder()
            if self._search_job:
                self.after_cancel(self._search_job)
            self._search_job = self.after(200, self.apply_log_search)

        self.log_search.bind("<KeyRelease>", searched)
        self.log_search.bind("<Escape>", lambda e: (self.log_search.delete(0, "end"), searched(),
                                                     self.focus_set()))
        self.after(50, placeholder)

        self.log_acc_btn = ttk.Button(tools, text="👤  All Accounts  ▾", command=self.pick_log_account,
                                      style="Card.TButton")
        self.log_acc_btn.pack(side="left", padx=(0, px(8)))
        ttk.Button(tools, text="⤓  Export", command=self.export_logs, style="Card.TButton").pack(side="left")
        ttk.Button(tools, text="Clear", command=self.clear_logs, style="Card.TButton").pack(
            side="left", padx=(px(8), 0))

        wrap = self.log_wrap = tk.Frame(card, bg=CARD)
        wrap.pack(fill="x", padx=px(2), pady=(px(0), px(6)))
        box = self.log_box = tk.Text(wrap, height=8, state="disabled", font=self.LOG_FONT,
                                     bg=CARD, fg="#e6e6e6", insertbackground=FG, relief="flat",
                                     bd=0, highlightthickness=0, selectbackground=SELECT,
                                     padx=px(10), pady=px(4), wrap="word", cursor="arrow")
        sb = ttk.Scrollbar(wrap, orient="vertical", command=box.yview)
        box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        box.pack(side="left", fill="x", expand=True)
        import tkinter.font as tkfont
        indent = tkfont.Font(font=self.LOG_FONT).measure("00:00:00  ● WARNING  ")
        box.tag_configure("line", lmargin2=indent)  # wrapped text lines up under the message
        box.tag_configure("time", foreground="#8a8a8a")
        box.tag_configure("name", foreground=CYAN, font=("Cascadia Mono", 9, "bold"))
        box.tag_configure("msg", foreground="#e6e6e6")
        box.tag_configure("day", foreground="#8a8a8a", justify="center")
        box.tag_configure("match", background="#264f78")
        box.tag_configure("flash", background=BTN_HOVER)
        for lv, (_, color) in LOG_LEVELS.items():
            box.tag_configure("lv_" + lv, foreground=color)
        box.tag_configure("msg_error", foreground="#fca5a5")
        box.tag_raise("match")
        box.bind("<Button-3>", self.log_menu)
        box.bind("<Double-Button-1>", lambda e: (self.copy_log_line(e, whole=False), "break")[1])
        if self.cfg.get("log_collapsed"):
            self.toggle_log_panel(save=False)
        self.render_log()

    def toggle_log_panel(self, save=True):
        collapsed = self.log_wrap.winfo_manager() == ""
        if collapsed:  # open it
            self.log_wrap.pack(fill="x", padx=px(2), pady=(px(0), px(6)))
            self.log_tools.pack(side="right")
            self.log_arrow.configure(text="▾")
            self.log_box.see("end")
        else:
            self.log_wrap.pack_forget()
            self.log_tools.pack_forget()
            self.log_arrow.configure(text="▸")
        if save:
            with self.lock:
                self.cfg["log_collapsed"] = not collapsed
            save_config(self.cfg)

    def log_matches(self, e):
        if self.log_account is not None and e["n"] != self.log_account:
            return False
        if self.log_query:
            hay = f'{e["m"]} {e["n"]} {self.shown_name(e["n"]) or ""} {LOG_LEVELS[e["lv"]][0]}'.lower()
            if self.log_query not in hay:
                return False
        return True

    def _insert_log(self, e):
        """Append one entry's line (and a day header when the day changes)."""
        box = self.log_box
        day = time.strftime("%Y-%m-%d", time.localtime(e["t"]))
        last = next((x for x in reversed(self.log_view) if x is not None), None)
        last_day = time.strftime("%Y-%m-%d", time.localtime(last["t"])) if last else None
        if day != last_day and (last_day is not None or day != time.strftime("%Y-%m-%d")):
            label = time.strftime("%A %d %B", time.localtime(e["t"]))
            box.insert("end", f"──────────  {label}  ──────────\n", "day")
            self.log_view.append(None)
        start = box.index("end-1c")
        lv = e["lv"] if e["lv"] in LOG_LEVELS else "info"
        label, _ = LOG_LEVELS[lv]
        box.insert("end", time.strftime("%H:%M:%S", time.localtime(e["t"])) + "  ", ("time", "line"))
        box.insert("end", "● " if label else "  ", ("lv_" + lv, "line"))
        box.insert("end", f"{label:<8} ", ("lv_" + lv, "line"))
        name = self.shown_name(e["n"])
        if name:
            box.insert("end", name + "  ", ("name", "line"))
        box.insert("end", e["m"] + "\n", ("msg_error" if lv == "error" else "msg", "line"))
        self.log_view.append(e)
        if self.log_query:
            pos = start
            while True:
                pos = box.search(self.log_query, pos, stopindex="end", nocase=True)
                if not pos:
                    break
                end = f"{pos}+{len(self.log_query)}c"
                box.tag_add("match", pos, end)
                pos = end

    def render_log(self):
        box = self.log_box
        shown = [e for e in self.activity.entries if self.log_matches(e)][-1000:]
        box.configure(state="normal")
        box.delete("1.0", "end")
        self.log_view = []
        for e in shown:
            self._insert_log(e)
        box.see("end")
        box.configure(state="disabled")
        self.update_log_count(len(shown))

    def update_log_count(self, shown=None):
        if shown is None:
            shown = sum(1 for e in self.log_view if e is not None)
        total = len(self.activity.entries)
        filtered = self.log_account is not None or self.log_query
        self.log_count.configure(text=f"{shown} of {total} events" if filtered else f"{total} events")

    def write_log(self, text, name=None, level=None):
        level = level if level in LOG_LEVELS else log_level(text)
        e = self.activity.add(level, name, text)
        if self.activity.trimmed():
            self.render_log()
            return
        if not self.log_matches(e):
            self.update_log_count()
            return
        box = self.log_box
        at_bottom = box.yview()[1] > 0.98
        box.configure(state="normal")
        self._insert_log(e)
        box.configure(state="disabled")
        if at_bottom:
            box.see("end")
        self.update_log_count()

    def apply_log_search(self):
        self._search_job = None
        self.log_query = self.log_search.get().strip().lower()
        self.render_log()

    def set_log_account(self, name):
        self.log_account = name
        label = self.shown_name(name) if name is not None else "All Accounts"
        self.log_acc_btn.configure(text=f"👤  {label}  ▾")
        self.render_log()

    def pick_log_account(self):
        menu = DarkMenu(self)
        menu.add_command("All Accounts", lambda: self.set_log_account(None))
        for a in self.snapshot_accounts():
            menu.add_command(self.shown_name(a["name"]), lambda n=a["name"]: self.set_log_account(n))
        menu.add_command("App Messages (no account)", lambda: self.set_log_account(""))
        b = self.log_acc_btn
        menu.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def log_entry_at(self, event):
        line = int(self.log_box.index(f"@{event.x},{event.y}").split(".")[0])
        if 1 <= line <= len(self.log_view):
            return line, self.log_view[line - 1]
        return line, None

    def entry_text(self, e):
        name = self.shown_name(e["n"])
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["t"]))
        return f'{stamp}  {LOG_LEVELS[e["lv"]][0]:<8} {name + "  " if name else ""}{e["m"]}'

    def copy_log_line(self, event, whole=True):
        line, e = self.log_entry_at(event)
        if e is None:
            return
        self.clipboard_clear()
        self.clipboard_append(self.entry_text(e) if whole else e["m"])
        box = self.log_box
        box.tag_remove("sel", "1.0", "end")
        box.tag_add("flash", f"{line}.0", f"{line}.end")
        self.after(600, lambda: box.tag_remove("flash", "1.0", "end"))
        self.log_count.configure(text="Copied ✓", fg=GREEN)
        self.after(1500, lambda: (self.log_count.configure(fg="#8a8a8a"), self.update_log_count()))

    def log_menu(self, event):
        line, e = self.log_entry_at(event)
        if e is None:
            return
        menu = DarkMenu(self)
        menu.add_command("📋  Copy Message", lambda: self.copy_log_line(event, whole=False))
        menu.add_command("📄  Copy Full Line", lambda: self.copy_log_line(event, whole=True))
        if e["n"] and self.log_account != e["n"]:
            menu.add_command(f"👤  Show Only {self.shown_name(e['n'])}",
                             lambda: self.set_log_account(e["n"]))
        if self.log_account is not None:
            menu.add_command("👥  Show All Accounts", lambda: self.set_log_account(None))
        menu.tk_popup(event.x_root, event.y_root)

    def clear_logs(self, confirm=True, source=None):
        """Delete every activity event (the saved history too)."""
        if confirm and not messagebox.askyesno(
                APP_TITLE, "Clear all activity logs?\n\nThis deletes the saved history too - "
                           "export it first if you want to keep it.", parent=self):
            return
        self.activity.clear()
        self.render_log()
        self.write_log("Activity log cleared" + (f" from {source}." if source else "."))

    def export_logs(self):
        """Save what the log shows now (filters apply) with usernames, links, IDs and
        paths scrubbed, so it's safe to share."""
        shown = [e for e in self.log_view if e is not None]
        if not shown:
            messagebox.showinfo(APP_TITLE, "There's nothing in the log to export.", parent=self)
            return
        names = {a["name"]: f"Account{i + 1:02d}" for i, a in enumerate(self.snapshot_accounts())}
        for e in shown:  # accounts removed since: still hidden
            if e["n"] and e["n"] not in names:
                names[e["n"]] = f"Account{len(names) + 1:02d}"
        filters = []
        if self.log_account is not None:
            filters.append("account " + (names.get(self.log_account) or "app messages"))
        if self.log_query:
            filters.append(f'search "{sanitize(self.log_query, names)}"')
        lines = [f"{APP_TITLE} - activity log (sanitized)",
                 f"Exported {time.strftime('%Y-%m-%d %H:%M:%S')}  ·  {len(shown)} events"
                 + (f"  ·  filtered: {', '.join(filters)}" if filters else ""),
                 "Usernames are replaced with Account01, Account02...; cookies, links, "
                 "IPs and file paths are removed.", ""]
        for e in shown:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["t"]))
            who = names.get(e["n"], "") if e["n"] else ""
            lines.append(f'{stamp}  {LOG_LEVELS[e["lv"]][0]:<8} {who + "  " if who else ""}'
                         f'{sanitize(e["m"], names)}')
        folder = Path.home() / "Downloads"
        if not folder.is_dir():
            folder = Path.home() / "Desktop"
        path = folder / f"neveridle-activity-{time.strftime('%Y%m%d-%H%M%S')}.txt"
        try:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"Couldn't save the log:\n{e}", parent=self)
            return
        if messagebox.askyesno(APP_TITLE, f"Saved {len(shown)} events to:\n{path}\n\n"
                                          "Usernames and private details were removed.\n"
                                          "Open the folder?", parent=self):
            import subprocess
            subprocess.Popen(["explorer", "/select,", str(path)])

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
        if BUBBLY:  # smooth rounded box + checkmark
            ss = 4
            fill, edge = (ACCENT, ACCENT) if checked else ("#f3f3f3", "#858585")
            img = _PILImage.new("RGBA", (n * ss, n * ss), (0, 0, 0, 0))
            d = _PILDraw.Draw(img)
            d.rounded_rectangle((0, 0, n * ss - 1, n * ss - 1), radius=n * ss * 0.32,
                                fill=fill, outline=edge, width=ss)
            if checked:
                d.line([(n * ss * x, n * ss * y) for x, y in ((0.25, 0.52), (0.43, 0.70), (0.76, 0.32))],
                       fill="#ffffff", width=max(ss, round(n * ss / 8)), joint="curve")
            return _PILTk.PhotoImage(img.resize((n, n), _PILImage.LANCZOS))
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
                self.runtime_text(a["id"]), self.shown_pid(a["id"]) or "")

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

    def update_runtime(self, acc_id=None):
        for i in ([acc_id] if acc_id else self.tree.get_children()):
            if self.tree.exists(i):
                self.tree.set(i, "runtime", self.runtime_text(i))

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
        Used by the Statistics window AND the phone view, so both always show the same."""
        rows = self.stats_rows()
        tot = {k: sum(r[1][k] for r in rows) for k in ("play", "expected", "up", "ok", "fail", "rec")}
        v = {}
        v["session"] = ((fmt_dur(time.time() - self.session_started), "since you pressed start")
                        if self.session_started else ("Idle", "press start to begin"))
        in_now = sum(1 for r in rows if r[2] is not None)
        v["play"] = (fmt_dur(tot["play"]), f"all accounts  ·  {in_now} in game now")
        v["ok"] = (str(tot["ok"]), "back in game after a disconnect")
        v["fail"] = (str(tot["fail"]), "attempts that didn't get back in")
        v["uptime"] = (fmt_pct(tot["up"], tot["expected"]), "in game while auto-rejoin was on")
        last = max((r for r in rows if r[4]), key=lambda r: r[4], default=None)
        v["last"] = ((fmt_ago(last[4]), self.shown_name(last[0]["name"])) if last
                     else ("never", "no disconnects yet"))
        best = max(rows, key=lambda r: max(r[3], r[2] or 0), default=None)
        best_s = max(best[3], best[2] or 0) if best else 0
        v["longest"] = ((fmt_dur(best_s), self.shown_name(best[0]["name"])) if best_s
                        else ("—", "no sessions yet"))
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

    def open_stats(self):
        """Statistics window behind the chart button (bottom right, next to the gear)."""
        if self.stats_win and self.stats_win.winfo_exists():
            self.stats_win.lift()
            return
        win = self.stats_win = tk.Toplevel(self)
        win.withdraw()
        win.title("Statistics")
        win.transient(self)
        win.minsize(px(760), px(420))
        body = ttk.Frame(win, padding=px(16))
        body.pack(fill="both", expand=True)

        head = tk.Frame(body, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="✦ STATISTICS", bg=BG, fg=ACCENT_HOVER, font=(FONT, 11, "bold")).pack(side="left")
        tk.Label(head, text="today, since midnight  ·  longest session and last disconnect: all time",
                 bg=BG, fg=FG_DIM, font=(FONT, 8)).pack(side="left", padx=(px(10), 0))

        # summary cards, 4 per row
        grid = tk.Frame(body, bg=BG)
        grid.pack(fill="x", pady=(px(10), px(4)))
        cards = {}
        colors = {"accent": ACCENT_HOVER, "cyan": CYAN, "good": GREEN, "bad": PINK, "warn": YELLOW}
        spec = [(k, label, colors[c]) for k, label, c in self.STATS_LABELS]
        for n, (key, label, color) in enumerate(spec):
            outer, inner = make_card(grid)
            outer.grid(row=n // 4, column=n % 4, sticky="nsew", padx=px(4), pady=px(4))
            value = tk.Label(inner, text="—", bg=CARD, fg=color, font=(FONT, 17, "bold"), anchor="w")
            value.pack(fill="x", padx=px(10), pady=(px(6), 0))
            tk.Label(inner, text=label, bg=CARD, fg=FG, font=(FONT, 9), anchor="w").pack(
                fill="x", padx=px(10))
            sub = tk.Label(inner, text="", bg=CARD, fg=FG_DIM, font=(FONT, 8), anchor="w")
            sub.pack(fill="x", padx=px(10), pady=(0, px(6)))
            cards[key] = (value, sub)
        for c in range(4):
            grid.columnconfigure(c, weight=1, uniform="card")

        # per-account table
        tk.Label(body, text="✦ PER ACCOUNT", bg=BG, fg=ACCENT_HOVER, font=(FONT, 9, "bold")).pack(
            anchor="w", pady=(px(10), px(4)))
        t_outer, t_card = make_card(body)
        t_outer.pack(fill="both", expand=True)
        cols = [("name", "Username", 150, "w"), ("session", "Session", 80, "center"),
                ("play", "Today", 80, "center"), ("ok", "Rejoins", 70, "center"),
                ("fail", "Failed", 65, "center"), ("uptime", "Uptime", 70, "center"),
                ("last", "Last Disconnect", 150, "center"), ("longest", "Longest", 80, "center"),
                ("rec", "Avg Recovery", 125, "center")]
        tree = ttk.Treeview(t_card, columns=[c[0] for c in cols], show="headings", height=8,
                            selectmode="none")
        for c, text, w, anchor in cols:
            tree.heading(c, text=text, anchor=anchor)
            tree.column(c, width=px(w), anchor=anchor, stretch=(c == "name"))
        tree.tag_configure("alt", background=ROW_ALT)
        tree.tag_configure("good", foreground=GREEN)
        tree.tag_configure("idle", foreground=FG_DIM)
        sy = ttk.Scrollbar(t_card, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sy.set)
        tree.pack(side="left", fill="both", expand=True, padx=px(2), pady=px(2))
        sy.pack(side="right", fill="y")

        foot = ttk.Frame(body)
        foot.pack(fill="x", pady=(px(12), 0))
        ttk.Label(foot, text="Uptime = time in game while auto-rejoin was on. Saved on this PC.",
                  foreground=FG_DIM, font=(FONT, 8)).pack(side="left")
        ttk.Button(foot, text="Done", command=win.destroy).pack(side="right")

        def reset():
            if messagebox.askyesno(APP_TITLE, "Reset all statistics?\nThis can't be undone.", parent=win):
                self.stat_store.reset()
                self.in_game_since.clear()
                refresh(once=True)

        ttk.Button(foot, text="Reset", command=reset, style="Danger.TButton").pack(
            side="right", padx=(0, px(8)))

        def refresh(once=False):
            if not win.winfo_exists():
                return
            summary, per_account = self.stats_summary()
            for key, (text, sub) in summary.items():
                cards[key][0].configure(text=text)
                cards[key][1].configure(text=sub)
            tree.delete(*tree.get_children())
            for n, row in enumerate(per_account):
                tags = ["good" if row["in_game"] else "idle"] + (["alt"] if n % 2 else [])
                tree.insert("", "end", tags=tags, values=tuple(row[c] for c in self.STATS_COLUMNS))
            if not once:
                win.after(2000, refresh)

        refresh()
        win.bind("<Escape>", lambda e: win.destroy())
        win.update_idletasks()
        w, h = max(win.winfo_reqwidth(), px(960)), win.winfo_reqheight()
        x = self.winfo_rootx() + (self.winfo_width() - w) // 2
        y = self.winfo_rooty() + (self.winfo_height() - h) // 2
        win.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")
        win.deiconify()
        dark_titlebar(win)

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
        self.fetch_game_names()

    def update_row(self, acc_id):
        if not self.tree.exists(acc_id):
            return
        for i, a in enumerate(self.snapshot_accounts()):
            if a["id"] == acc_id:
                self.tree.item(acc_id, values=self.row_values(a), tags=self.row_tags(a, i))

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

    def edit(self):
        sel = self.selected(need_one=True)
        if not sel:
            return
        with self.lock:
            acc = dict(self.find(sel[0]))
        dlg = AccountDialog(self, acc)
        if not dlg.result:
            return
        with self.lock:
            self.find(sel[0]).update(dlg.result)
        self.persist()
        self.watcher.wake.set()
        if self.engine and (acc["place_id"], acc["link_code"]) != (dlg.result["place_id"], dlg.result["link_code"]):
            self.write_log(f"[{dlg.result['name']}] New game saved. Click 'Launch Selected' to switch now.")

    def remove(self):
        sel = self.selected()
        if not sel:
            return
        if not messagebox.askyesno(APP_TITLE, f"Remove {len(sel)} account(s)? Their windows stay open.", parent=self):
            return
        with self.lock:
            self.cfg["accounts"] = [a for a in self.cfg["accounts"] if a["id"] not in sel]
        self.persist()
        for i in sel:  # their saved browser logins go too
            threading.Thread(target=remove_browser_profile, args=(i,), daemon=True).start()

    def open_browser(self):
        """Open Chrome logged in as each selected account (like Account Manager)."""
        sel = self.selected()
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

        def row(r, label, hint, var, lo, hi, save):
            ttk.Label(body, text=label).grid(row=r * 2, column=0, sticky="w", pady=(px(8) if r else 0, 0))
            sb = ttk.Spinbox(body, from_=lo, to=hi, width=6, textvariable=var, command=save)
            sb.grid(row=r * 2, column=1, sticky="e", padx=(px(16), 0), pady=(px(8) if r else 0, 0))
            sb.bind("<FocusOut>", lambda e: save())
            sb.bind("<Return>", lambda e: save())
            ttk.Label(body, text=hint, foreground=FG_DIM, font=(FONT, 8)).grid(
                row=r * 2 + 1, column=0, columnspan=2, sticky="w")

        row(0, "⏱  Check Every (seconds)", "How often auto-rejoin checks each window.",
            self.interval, 5, 300, self.save_interval)
        row(1, "🚀  Launch Gap (seconds)", f"Time from one account's launch to the next "
                                          f"({MIN_LAUNCH_GAP} minimum).",
            self.delay, MIN_LAUNCH_GAP, 120, self.save_delay)

        ttk.Label(body, text="🧩  Roblox Version").grid(row=4, column=0, sticky="w", pady=(px(8), 0))
        ver = tk.StringVar(value=self.cfg["settings"].get("roblox_version", "newest"))
        pick = ttk.Frame(body)
        pick.grid(row=4, column=1, sticky="e", padx=(px(16), 0), pady=(px(8), 0))
        for text, value in (("Newest", "newest"), ("Previous", "previous")):
            ttk.Radiobutton(pick, text=text, variable=ver, value=value,
                            command=lambda: self.set_roblox_version(ver.get())).pack(side="left", padx=(px(6), 0))
        ttk.Label(body, text="Previous runs the version before the newest, for every account.",
                  foreground=FG_DIM, font=(FONT, 8)).grid(row=5, column=0, columnspan=2, sticky="w")

        bub = tk.Label(body, text="  ✨ Bubbly Look", font=(FONT, 9), bg=BG, fg=FG, compound="left",
                       image=self.box_on if self.bubbly_var.get() else self.box_off, cursor="hand2")
        bub.grid(row=6, column=0, columnspan=2, sticky="w", pady=(px(14), 0))
        ttk.Label(body, text="Rounded buttons and cards. Takes effect after reopening the app.",
                  foreground=FG_DIM, font=(FONT, 8)).grid(row=7, column=0, columnspan=2, sticky="w")

        def flip_bubbly(_e=None):
            self.bubbly_var.set(not self.bubbly_var.get())
            bub.configure(image=self.box_on if self.bubbly_var.get() else self.box_off)
            with self.lock:
                self.cfg["rounded"] = self.bubbly_var.get()
            self.persist()

        bub.bind("<Button-1>", flip_bubbly)

        def close():
            self.save_interval()
            self.save_delay()
            win.destroy()

        ttk.Label(body, text="📱  Phone View").grid(row=8, column=0, sticky="w", pady=(px(14), 0))
        links = ttk.Frame(body)
        links.grid(row=8, column=1, sticky="e", padx=(px(16), 0), pady=(px(14), 0))
        ttk.Button(links, text="New Link", command=self.new_phone_link).pack(side="left", padx=(0, px(6)))
        ttk.Button(links, text="Show Link", command=self.show_phone_link).pack(side="left")
        ttk.Label(body, text="Watch and control it from your phone (same Wi-Fi, or anywhere with Tailscale).",
                  foreground=FG_DIM, font=(FONT, 8)).grid(row=9, column=0, columnspan=2, sticky="w")

        ctl = tk.Label(body, text="  🎮 Allow Control From Phone", font=(FONT, 9), bg=BG, fg=FG,
                       compound="left", cursor="hand2",
                       image=self.box_on if self.cfg["web"].get("control", False) else self.box_off)
        ctl.grid(row=10, column=0, columnspan=2, sticky="w", pady=(px(10), 0))
        ttk.Label(body, text="Start/stop, rejoin, enable and close accounts from the phone page.",
                  foreground=FG_DIM, font=(FONT, 8)).grid(row=11, column=0, columnspan=2, sticky="w")

        def flip_control(_e=None):
            with self.lock:
                self.cfg["web"]["control"] = not self.cfg["web"].get("control", False)
                on = self.cfg["web"]["control"]
            ctl.configure(image=self.box_on if on else self.box_off)
            self.persist()

        ctl.bind("<Button-1>", flip_control)

        def check_row(r, text, hint, is_on, flip):
            lbl = tk.Label(body, text=text, font=(FONT, 9), bg=BG, fg=FG, compound="left", cursor="hand2",
                           image=self.box_on if is_on() else self.box_off)
            lbl.grid(row=r, column=0, columnspan=2, sticky="w", pady=(px(10), 0))
            ttk.Label(body, text=hint, foreground=FG_DIM, font=(FONT, 8)).grid(
                row=r + 1, column=0, columnspan=2, sticky="w")

            def clicked(_e=None):
                flip()
                lbl.configure(image=self.box_on if is_on() else self.box_off)
            lbl.bind("<Button-1>", clicked)

        check_row(12, "  🖥 Start With Windows", "Opens NeverIdle (minimized) when you log in to Windows.",
                  startup_enabled, lambda: self.set_startup(not startup_enabled()))
        check_row(14, "  ▶ Start Rejoining When NeverIdle Opens",
                  "Presses start for you, so it keeps going on its own after a restart.",
                  lambda: self.cfg["settings"].get("auto_start", False), self.flip_auto_start)

        ttk.Label(body, text="🧭  Setup Wizard").grid(row=16, column=0, sticky="w", pady=(px(14), 0))
        ttk.Button(body, text="Run Again", command=lambda: (close(), self.open_wizard())).grid(
            row=16, column=1, sticky="e", padx=(px(16), 0), pady=(px(14), 0))
        ttk.Label(body, text="Walks you through adding accounts and these options.",
                  foreground=FG_DIM, font=(FONT, 8)).grid(row=17, column=0, columnspan=2, sticky="w")

        ttk.Label(body, text=f"{APP_TITLE} v{APP_VERSION}", foreground=FG_DIM, font=(FONT, 8)).grid(
            row=18, column=0, sticky="sw", pady=(px(16), 0))
        ttk.Button(body, text="Done", command=close).grid(row=18, column=0, columnspan=2,
                                                          sticky="e", pady=(px(16), 0))
        win.protocol("WM_DELETE_WINDOW", close)
        win.bind("<Escape>", lambda e: close())
        win.update_idletasks()  # open it near the gear (bottom right of the app)
        x = self.winfo_rootx() + self.winfo_width() - win.winfo_reqwidth() - px(20)
        y = self.winfo_rooty() + self.winfo_height() - win.winfo_reqheight() - px(60)
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    def keep_roblox_versions(self):
        """Every 10 minutes: save a copy of a newly installed Roblox version, so it's still
        there for Roblox Version -> Previous after Roblox updates and deletes it."""
        while True:
            try:
                for label in save_installed_versions():
                    self.post("log", f"Saved a copy of Roblox {label} (for Roblox Version: Previous).", None)
            except Exception:
                pass
            time.sleep(600)

    def set_roblox_version(self, choice):
        with self.lock:
            self.cfg["settings"]["roblox_version"] = choice
        self.persist()
        if choice == "previous":
            prev = previous_version()
            self.write_log(f"New launches will use the previous Roblox version ({version_label(prev)})."
                           if prev else "No previous Roblox version is saved yet, so launches stay on "
                           "the newest until Roblox updates (NeverIdle saves the old one then).")
        else:
            self.write_log("New launches will use the newest Roblox version.")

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

    def start(self):
        if not any(a["enabled"] for a in self.snapshot_accounts()):
            messagebox.showinfo(APP_TITLE, "Add at least one enabled account first.", parent=self)
            return
        if getattr(self, "oneshot", None) and self.oneshot.is_alive():
            messagebox.showinfo(APP_TITLE, "Still rejoining the selected accounts - press start "
                                           "again once that's done.", parent=self)
            return
        self.engine = Engine(self)
        self.engine.start()
        self.session_started = time.time()
        self.set_running(True)

    def update_kill_label(self, _e=None):
        """Kill / Kill (2) / Kill all, depending on what's selected."""
        rows, sel = self.tree.get_children(), self.tree.selection()
        if not sel:
            text = "☠  Kill"
        elif set(sel) == set(rows):
            text = "☠  Kill All"
        else:
            text = f"☠  Kill ({len(sel)})"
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
        targets = []
        for i in sel:
            a = self.find(i)
            pid = self.pids.get(i) or self.win_pid.get(i)
            if a and pid and psutil.pid_exists(pid):
                targets.append((a, pid))
        if not targets:
            self.write_log("None of the selected accounts have a Roblox window open.")
            return
        names = ", ".join(self.shown_name(a["name"]) for a, _ in targets)
        msg = f"Close the Roblox window of {len(targets)} account(s)?\n\n{names}"
        if self.engine:
            msg += "\n\nThey'll be disabled too, or auto-rejoin would just open them again."
        if not messagebox.askyesno(APP_TITLE, msg, parent=self):
            return
        if self.engine:
            on = [a["id"] for a, _ in targets if a["enabled"]]
            if on:
                self.toggle_ids(on)
            for a, _ in targets:
                self.engine.cmds.put(("close", a["id"]))
        for a, pid in targets:
            kill(pid)
            self.write_log("Killed its Roblox window" + (" (and disabled it)." if self.engine else "."),
                           a["name"], "warning")

    def kill_all(self):
        """Close every Roblox window and background process."""
        procs = _roblox_procs()
        if not procs:
            self.write_log("No Roblox windows are open.")
            return
        games = sum(1 for p in procs if not _idle_tray(p))
        msg = f"Close all {games} Roblox window(s)"
        if len(procs) > games:
            msg += f" and {len(procs) - games} background tray process(es)"
        msg += "?"
        if self.engine:
            msg += "\n\nAuto-rejoin will be stopped too, or it would just open them again."
        if not messagebox.askyesno(APP_TITLE, msg, parent=self):
            return
        self.close_all_now(procs)

    def close_all_now(self, procs=None):
        procs = _roblox_procs() if procs is None else procs
        if self.engine:
            self.stop()
        batch = getattr(self, "oneshot", None)
        batch_running = bool(batch and batch.is_alive())
        if batch_running:  # Launch Selected still working through its list: stop it
            self.oneshot_stop.set()
            self.write_log("Cancelled the remaining launches.", level="warning")
        for p in procs:
            if p["tray"]:
                try:
                    _remove_tray_icons(p["pid"])  # no ghost tray icons left behind
                except Exception:
                    pass
            kill(p["pid"])
        self.write_log(f"Killed all Roblox instances ({len(procs)} process(es)).")
        if batch_running:
            # a launch already handed to Roblox can still open its window a few seconds
            # from now: close windows that open after this point logged into one of that
            # batch's accounts (anything else, e.g. Roblox you open yourself, stays)
            since, ids = time.time() - 1, {pp["pid"] for pp in procs}
            batch_accs = list(getattr(self, "oneshot_accounts", []))

            def sweep():
                uids = set()
                for acc in batch_accs:
                    try:
                        uids.add(int(get_user(acc["cookie"])["id"]))
                    except Exception:
                        pass
                if not uids:
                    return
                batch.join(timeout=30)
                deadline = time.time() + 20
                while time.time() < deadline:
                    time.sleep(2)
                    for p in _roblox_procs():
                        if p["pid"] in ids or p["started"] < since or _idle_tray(p):
                            continue
                        who = window_userid(p["pid"])
                        if who is None:
                            continue  # hasn't logged who it is yet: look again next round
                        ids.add(p["pid"])
                        if who in uids:
                            kill(p["pid"])
                            self.post("log", f"Closed a window from the cancelled launches "
                                             f"(PID {p['pid']}).", None, "warning")

            threading.Thread(target=sweep, daemon=True).start()

    def stop(self):
        if self.engine:
            self.engine.stop_evt.set()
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
        secs = self.get_settings()["check_interval_sec"]
        if running:
            self.bar.configure(fg=FG, text=f"LIVE  ·  scanning every {secs}s for crashes, disconnects, "
                                           "error codes, frozen windows & home-screen idlers")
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

    def rejoin_ids(self, sel):
        if self.engine:  # auto-rejoin is on: let it do it, so it keeps watching them
            for i in sel:
                self.engine.cmds.put(("rejoin", i))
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
        self.oneshot_accounts = accs

        def worker():
            for n, acc in enumerate(accs):
                if stop.is_set():
                    return
                started = time.time()
                try:
                    note = quick_launch(acc, settings)
                    self.post("log", f"Launched {note}." if note else "Launched.", acc["name"])
                except Exception as e:
                    self.post("log", f"Couldn't launch: {e}", acc["name"])
                if n < len(accs) - 1 and stop.wait(max(0, gap - (time.time() - started))):
                    return

        self.oneshot = threading.Thread(target=worker, daemon=True)
        self.oneshot.start()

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
            self.write_log("Phone view is off.")

    def auto_start(self):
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
                        self.post("update", tag, d.get("html_url") or
                                  f"https://github.com/{GITHUB_REPO}/releases/latest")
            except Exception:
                pass  # offline or rate-limited: try again next launch
        threading.Thread(target=worker, daemon=True).start()

    def show_update(self, tag, url):
        import webbrowser
        self.write_log(f"NeverIdle {tag} is out (you have {APP_VERSION}). Click Update in the bottom "
                       "right to download it.", level="info")
        ttk.Button(self.foot, text=f"↑  Update to v{tag}", style="Accent.TButton", cursor="hand2",
                   command=lambda: webbrowser.open(url)).pack(side="right", padx=(0, px(8)))

    # ---------------------------------------------------------- phone control
    def web_command(self, cmd, acc_id):
        """A button pressed on the phone page. Same result as the desktop button, minus
        any pop-up (nobody may be at the PC to answer it)."""
        if not self.cfg["web"].get("control", False):
            return
        a = self.find(acc_id) if acc_id else None
        name = a["name"] if a else None
        if cmd == "start":
            if self.engine:
                return
            if not any(x["enabled"] for x in self.snapshot_accounts()):
                self.write_log("Phone: can't start - no enabled accounts.", level="warning")
                return
            if getattr(self, "oneshot", None) and self.oneshot.is_alive():
                self.write_log("Phone: can't start yet - still launching the last batch.", level="warning")
                return
            self.write_log("Start pressed on phone.")
            self.engine = Engine(self)
            self.engine.start()
            self.session_started = time.time()
            self.set_running(True)
        elif cmd == "stop":
            if self.engine:
                self.write_log("Stop pressed on phone.")
                self.stop()
        elif cmd == "rejoin_all":
            ids = [x["id"] for x in self.snapshot_accounts() if x["enabled"]]
            if ids:
                self.write_log("Rejoin all pressed on phone.")
                self.rejoin_ids(ids)
        elif cmd == "clear_logs":
            self.clear_logs(confirm=False, source="phone")
        elif cmd == "close_all":
            self.write_log("Close all pressed on phone.", level="warning")
            if _roblox_procs() or self.engine:
                self.close_all_now()
            else:
                self.write_log("No Roblox windows are open.")
        elif not a:
            return
        elif cmd == "rejoin":
            if not a["enabled"]:
                self.write_log("Phone: it's disabled - turn it on first.", name, "warning")
                return
            self.write_log("Rejoin requested from phone.", name)
            self.rejoin_ids([acc_id])
        elif cmd == "toggle":
            self.write_log(("Disabled" if a["enabled"] else "Enabled") + " from phone.", name)
            self.toggle_ids([acc_id])
        elif cmd == "close":
            # disable it too, or auto-rejoin would just open it again
            if a["enabled"]:
                self.toggle_ids([acc_id])
            pid = self.pids.get(acc_id) or self.win_pid.get(acc_id)
            if self.engine:
                self.engine.cmds.put(("close", acc_id))
            if pid:
                kill(pid)
            self.write_log("Closed from phone (and disabled, so it stays closed).", name, "warning")

    # ------------------------------------------------------------- phone view
    def start_web(self):
        w = self.cfg["web"]
        if not w.get("enabled", False):
            return
        self.persist()  # saves the generated key so the phone link stays the same
        self.web = WebView(self, int(w.get("port", 8765)), w["key"])
        try:
            self.web.start()
        except OSError as e:
            self.web = None
            self.write_log(f"Couldn't start the phone view on port {w.get('port')}: {e}")
            return
        self.write_log("Phone view is on - the link is in ⚙ Settings.")

    def show_phone_link(self):
        if not self.web:
            if self.cfg["web"].get("enabled"):
                messagebox.showinfo(APP_TITLE, "The phone view couldn't start - the activity log "
                                               "says why.", parent=self)
                return
            if not messagebox.askyesno(APP_TITLE, "Turn on the phone view?\n\nIt lets a phone on the "
                                                  "same Wi-Fi (or on Tailscale) see account names, statuses and the log "
                                                  "(never cookies), using a private link.", parent=self):
                return
            with self.lock:
                self.cfg["web"]["enabled"] = True
            self.start_web()
            if not self.web:
                return
        self.phone_link_window(self.web.url(), self.web.tailscale_url())

    def new_phone_link(self):
        """Replace the phone-view key, so every link handed out before stops working."""
        parent = self.settings_win if self.settings_win and self.settings_win.winfo_exists() else self
        if not messagebox.askyesno(APP_TITLE, "Make a new phone link?\n\nThe old link stops working "
                                              "right away, on every phone that has it.", parent=parent):
            return
        key = secrets.token_urlsafe(16)
        with self.lock:
            self.cfg["web"]["key"] = key
        self.persist()
        if self.web:
            self.web.key = key  # the running server checks view.key on every request
        self.write_log("New phone link made - old links no longer work.", level="warning")
        if self.web:
            self.phone_link_window(self.web.url(), self.web.tailscale_url())

    def phone_link_window(self, url, ts_url):
        """Both phone-view links, each with its own Copy button."""
        parent = self.settings_win if self.settings_win and self.settings_win.winfo_exists() else self
        win = tk.Toplevel(parent)
        win.title("Phone view")
        win.resizable(False, False)
        win.transient(parent)
        dark_titlebar(win)
        body = ttk.Frame(win, padding=px(16))
        body.pack(fill="both", expand=True)
        r = 0

        def link_row(title, hint, link):
            nonlocal r
            ttk.Label(body, text=title, font=(FONT, 10, "bold")).grid(
                row=r, column=0, columnspan=2, sticky="w", pady=(px(12) if r else 0, 0))
            ttk.Label(body, text=hint, foreground=FG_DIM, font=(FONT, 8)).grid(
                row=r + 1, column=0, columnspan=2, sticky="w")
            ent = ttk.Entry(body, width=52)
            ent.insert(0, link)
            ent.configure(state="readonly")
            ent.grid(row=r + 2, column=0, sticky="nswe", pady=(px(4), 0))
            btn = ttk.Button(body, text="Copy")

            def copy():
                self.clipboard_clear()
                self.clipboard_append(link)
                btn.configure(text="Copied ✓")
                win.after(1500, lambda: btn.winfo_exists() and btn.configure(text="Copy"))

            btn.configure(command=copy)
            btn.grid(row=r + 2, column=1, sticky="nse", padx=(px(8), 0), pady=(px(4), 0))
            r += 3

        if ts_url:
            link_row("🌍  Anywhere (Tailscale)",
                     "Works on cellular or any Wi-Fi. Your phone needs Tailscale on too.", ts_url)
        link_row("🏠  Same Wi-Fi", "Only works when your phone is on the same Wi-Fi as this PC.", url)
        if not ts_url:
            ttk.Label(body, text="To use it away from home, install Tailscale on this PC and your "
                                 "phone, then open this again.", foreground=FG_DIM,
                      font=(FONT, 8), wraplength=px(460), justify="left").grid(
                row=r, column=0, columnspan=2, sticky="w", pady=(px(10), 0))
            r += 1
        ttk.Label(body, text="Anyone with a link who can reach this PC can see account names and "
                             "the log (never cookies). Keep the link private; if it leaks, use New Link "
                             "in Settings. The Wi-Fi link isn't encrypted, so on public Wi-Fi (school, "
                             "café) use the Tailscale link or turn the phone view off. If it won't load, "
                             "allow NeverIdle through Windows Firewall on Private networks only.",
                  foreground=FG_DIM, font=(FONT, 8), wraplength=px(460), justify="left").grid(
            row=r, column=0, columnspan=2, sticky="w", pady=(px(12), 0))
        ttk.Button(body, text="Done", command=win.destroy).grid(
            row=r + 1, column=0, columnspan=2, sticky="e", pady=(px(14), 0))
        win.bind("<Escape>", lambda e: win.destroy())
        win.update_idletasks()  # centre it over the window it came from
        x = parent.winfo_rootx() + (parent.winfo_width() - win.winfo_reqwidth()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - win.winfo_reqheight()) // 2
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        win.grab_set()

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
        """Quit completely: stop auto-rejoin, any 'Launch Selected' batch, the status
        watcher and the phone view, then end the process. Roblox windows stay open."""
        if self.engine:
            if not messagebox.askyesno(APP_TITLE, "Stop watching and quit?\nRoblox windows stay open, "
                                                  "but crashed ones won't rejoin.", parent=self):
                return
        if self.engine:
            self.engine.stop_evt.set()
        if getattr(self, "oneshot_stop", None):
            self.oneshot_stop.set()
        self.watcher.stop_evt.set()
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
        try:
            self.save_window_geometry()
        except Exception:
            pass
        try:
            self.activity.clear()  # the next launch starts with an empty log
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
    if "--minimized" in sys.argv:  # started with Windows
        app.iconify()
    app.mainloop()
    shutdown(app.lock)  # the window is gone however it was closed: end every thread with it
