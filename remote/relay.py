"""NeverIdle Remote relay.

Serves the Remote page and passes messages between NeverIdle on a PC and the phones paired
with it. Everything a PC and its phones say to each other is end-to-end encrypted with a
key per phone, agreed using ECDH P-256 and a one-time code. The relay only
sees which room a connection is in, and how much traffic passes. It stores nothing.

Rooms: the PC proves it owns a room with a secret token; the room's name is
sha256(token)[:32], so nothing has to be stored here.
Pairing: the PC opens an 8-character code for 120 s; the first phone that enters it is
connected to that PC. The PC verifies a client proof before saving the device.

Run:  pip install -r requirements.txt  then  python relay.py   (PORT env var, default 8080)
It must be served over https (phones need it): Render does that for you, see README.md.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

from aiohttp import WSMsgType, web

# Existing Git-linked Render services may predate the Blueprint settings.
ON_RENDER = os.environ.get("RENDER") == "true" and bool(os.environ.get("RENDER_EXTERNAL_HOSTNAME"))
HERE = Path(__file__).resolve().parent
ICON = HERE / "icon.png"
ROOM_RE = re.compile(r"[0-9a-f]{32}")
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_RE = re.compile(f"[{CODE_ALPHABET}]{{8}}")
LOOKUP_RE = re.compile(r"[0-9A-F]{64}")
PAIR_SECONDS = 120


def pairing_lookup(value):
    # Older clients send the code itself. New clients send only a lookup digest.
    if CODE_RE.fullmatch(value):
        return hashlib.sha256(value.encode()).hexdigest().upper()
    return value



MAX_ROOMS = 5000
MAX_PHONES = 16             # phones open at once in one room
MAX_FROM_PHONE = 16 * 1024  # a phone only sends small requests
MAX_FROM_PC = 4 * 1024 * 1024
PHONE_RATE = 20             # requests per second a phone may send
PAIR_TRIES = 20             # pairing attempts per address per 10 minutes
FRAME_RE = re.compile(r"[A-Za-z0-9_.-]+")


class Room:
    def __init__(self):
        self.pc = None
        self.phones = {}  # connection id -> websocket
        self.code = None  # open pairing code, if any


rooms = {}
codes = {}  # pairing code -> (room name, expires)
tries = {}  # address -> (attempts, window start)


def room_of(token):
    return hashlib.sha256(token.encode()).hexdigest()[:32]


def client_ip(request):
    # Render (and most hosts) put the real address first in X-Forwarded-For
    fwd = request.headers.get("X-Forwarded-For", "")
    return fwd.split(",")[0].strip() or request.remote or "?"


def allow_pair_try(ip):
    now = time.time()
    for k in [k for k, (_n, t) in tries.items() if now - t > 600]:
        del tries[k]
    n, start = tries.get(ip, (0, now))
    tries[ip] = (n + 1, start)
    return n < PAIR_TRIES


async def send(ws, text):
    try:
        await ws.send_str(text)
    except Exception:
        pass


async def tell_phones(room, online):
    for ws in list(room.phones.values()):
        await send(ws, '{"sys":"pc","online":%s}' % ("true" if online else "false"))


def close_code(room):
    if room.code:
        codes.pop(room.code, None)
        room.code = None


def drop_if_empty(name):
    r = rooms.get(name)
    if r and not r.pc and not r.phones:
        close_code(r)
        rooms.pop(name, None)


async def pc_session(ws, name, room):
    old, room.pc = room.pc, ws
    if old is not None:
        await old.close(code=4000, message=b"replaced")
    await tell_phones(room, True)
    async for msg in ws:
        if msg.type != WSMsgType.TEXT:
            continue
        if msg.data == "ping":
            await send(ws, "pong")
            continue
        try:
            m = json.loads(msg.data)
        except ValueError:
            continue
        if not isinstance(m, dict):
            continue
        if "to" in m:  # {"to": phone id, "d": frame}
            d, phone = m.get("d"), room.phones.get(str(m["to"]))
            if phone is not None and isinstance(d, str) and FRAME_RE.fullmatch(d):
                await send(phone, d)
        elif "pair_open" in m:  # {"pair_open": "ABCD2345"}
            code = pairing_lookup(str(m["pair_open"]))
            close_code(room)
            if LOOKUP_RE.fullmatch(code) and code not in codes:
                room.code = code
                codes[code] = (name, time.time() + PAIR_SECONDS)
                await send(ws, '{"sys":"pair_open","ok":true}')
            else:
                await send(ws, '{"sys":"pair_open","ok":false}')
        elif "pair_close" in m:
            close_code(room)


async def phone_session(ws, room, cid):
    tokens, last = PHONE_RATE, time.monotonic()
    async for msg in ws:
        if msg.type != WSMsgType.TEXT:
            continue
        if msg.data == "ping":
            await send(ws, "pong")
            continue
        now = time.monotonic()
        tokens = min(PHONE_RATE, tokens + (now - last) * PHONE_RATE)
        last = now
        if tokens < 1 or not FRAME_RE.fullmatch(msg.data):
            continue
        tokens -= 1
        if room.pc is None:
            await send(ws, '{"sys":"pc","online":false}')
            continue
        await send(room.pc, json.dumps({"from": cid, "d": msg.data}))


async def ws_handler(request):
    role = request.query.get("role", "phone")
    code = pairing_lookup(request.query.get("pair", "").upper())
    name = request.query.get("room", "")
    if role == "pc":
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not ROOM_RE.fullmatch(name) or len(token) < 32 or not hmac.compare_digest(room_of(token), name):
            return web.Response(status=403, text="not this room's PC")
    elif not code and not ROOM_RE.fullmatch(name):
        return web.Response(status=400, text="bad room")

    ws = web.WebSocketResponse(heartbeat=30, max_msg_size=MAX_FROM_PC if role == "pc" else MAX_FROM_PHONE)
    await ws.prepare(request)

    if code:  # a phone entering a pairing code: find the PC that opened it
        found = codes.get(code)
        error = None
        if not allow_pair_try(client_ip(request)):
            error = "Too many tries. Wait a few minutes, then try again."
        elif not LOOKUP_RE.fullmatch(code) or not found or found[1] < time.time():
            error = "That code didn't work. Codes last 2 minutes: make a new one on the PC."
        elif found[0] not in rooms or rooms[found[0]].pc is None:
            error = "The PC went offline. Try again."
        if error:
            await send(ws, json.dumps({"sys": "pair", "ok": False, "error": error}))
            await ws.close()
            return ws
        name = found[0]
        close_code(rooms[name])  # one phone per code
    if name not in rooms and len(rooms) >= MAX_ROOMS:
        await ws.close(code=1013, message=b"busy")
        return ws
    room = rooms.setdefault(name, Room())
    cid = secrets.token_hex(8)
    try:
        if role == "pc":
            await pc_session(ws, name, room)
        else:
            if len(room.phones) >= MAX_PHONES:
                await ws.close(code=1013, message=b"too many phones")
                return ws
            room.phones[cid] = ws
            if code:
                await send(room.pc, json.dumps({"sys": "joined", "cid": cid}))
                await send(ws, '{"sys":"pair","ok":true}')
            else:
                await send(ws, '{"sys":"pc","online":%s}' % ("true" if room.pc else "false"))
            await phone_session(ws, room, cid)
    finally:
        if role == "pc":
            if room.pc is ws:
                room.pc = None
                close_code(room)
                await tell_phones(room, False)
        elif room.phones.get(cid) is ws:
            del room.phones[cid]
            if room.pc is not None:
                await send(room.pc, json.dumps({"sys": "left", "cid": cid}))
        drop_if_empty(name)
    return ws


HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'sha256-__HASH__'; style-src 'unsafe-inline'; "
                               "img-src 'self'; connect-src 'self'; manifest-src 'self'; "
                               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Strict-Transport-Security": "max-age=31536000",
    "Cache-Control": "no-store",
}


async def page(_request):
    return web.Response(text=PAGE, content_type="text/html", headers=HEADERS)


async def icon(_request):
    if not ICON.exists():
        raise web.HTTPNotFound()
    return web.Response(body=ICON.read_bytes(), content_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})


async def health(_request):
    return web.Response(text="ok")


@web.middleware
async def require_tls(request, handler):
    forwarded = (os.environ.get("TRUST_TLS_PROXY", "1" if ON_RENDER else "0") == "1" and
                 request.headers.getall("X-Forwarded-Proto", []) == ["https"])
    if request.path != "/healthz" and not (request.secure or forwarded):
        raise web.HTTPForbidden(text="HTTPS required")
    return await handler(request)


def make_app():
    app = web.Application(middlewares=[require_tls])
    app.add_routes([web.get("/", page), web.get("/ws", ws_handler),
                    web.get("/icon.png", icon), web.get("/healthz", health)])
    return app


# The Remote page (same look as the app). It holds no data: everything comes from the PC.
PAGE = r"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#292929">
<title>NeverIdle Remote</title>
<meta name="apple-mobile-web-app-title" content="NeverIdle">
<link rel="icon" type="image/png" href="__ICON_URL__">
<link rel="apple-touch-icon" href="__ICON_URL__">
<style>
  /* same colors and flat square look as the desktop app */
  :root { --bg:#292929; --card:#1e1f28; --field:#3a3a3a; --row:var(--card); --edge:#828790; --border:#0d0d0d;
          --hover:#3a3a3a; --fg:#ffffff; --dim:#a0a0a0; --faint:#8a8a8a; --good:#34d399; --warn:#fbbf24;
          --bad:#ff6b6b; --red:#f87171; --cyan:#22d3ee; --blue:#60a5fa; --accent:#4ca0e8; --select:#4a4a4a; }
  * { box-sizing:border-box; -webkit-tap-highlight-color:transparent; }
  html, body { height:100%; }
  body { margin:0; background:var(--bg); color:var(--fg); font:14px/1.4 "Segoe UI", -apple-system, system-ui, Roboto, sans-serif;
         height:100vh; height:100dvh; overflow:hidden; display:flex; flex-direction:column;
         padding:calc(6px + env(safe-area-inset-top)) 10px calc(8px + env(safe-area-inset-bottom)); }
  header { display:flex; align-items:center; gap:10px; padding:4px 2px 8px; flex:none; }
  header img { width:30px; height:30px; border-radius:6px; }
  header h1 { font-size:17px; margin:0; flex:1; }
  header h1 span { color:var(--dim); }
  /* the dashboard sits in one centred column, like the pairing screen */
  header, #msg, .tabs, .view, #bar { width:100%; max-width:1040px; margin-left:auto; margin-right:auto; }
  .pill { max-width:44%; overflow:hidden; text-overflow:ellipsis; font-size:12px; padding:4px 11px; background:var(--bg);
          border:1px solid var(--border); color:var(--dim); white-space:nowrap; }
  .pill.live { color:var(--good); }
  .tabs { display:flex; gap:6px; flex:none; margin-bottom:8px; }
  .tabs button { flex:1; font-family:inherit; font-size:14px; color:var(--dim); background:var(--bg);
                 border:1px solid var(--border); border-radius:0; padding:8px 0; }
  .tabs button.on { color:var(--fg); background:var(--select); border-color:var(--select); }
  .view { display:none; flex:1 1 0; min-height:0; flex-direction:column; gap:8px; }
  .view.on { display:flex; }
  .card { background:var(--card); border:1px solid var(--edge); padding:10px 12px;
          display:flex; flex-direction:column; min-height:0; }
  .title { display:flex; align-items:center; gap:8px; font-size:11px; letter-spacing:.06em;
           color:var(--faint); margin-bottom:6px; flex:none; }
  .title .sub { color:var(--faint); letter-spacing:0; }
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
  .acc .n { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .thead .ck, .acc .ck { width:16px; text-align:center; }
  .acc .rt { font-variant-numeric:tabular-nums; }
  .acc .meta { font-size:12px; margin:2px 0 0 26px; }
  .dot { width:10px; height:10px; border-radius:50%; flex:none; background:transparent; }
  .dot.game { background:#22c55e; } .dot.online { background:#3b82f6; }
  .good { color:var(--good); } .warn { color:var(--warn); } .bad { color:var(--bad); } .idle { color:var(--dim); }
  #logCard { flex:1 1 0; }
  .activity-head { display:flex; flex-direction:column; flex:none; gap:6px; }
  #activity { background:none; border:0; font-family:inherit; padding:0; margin:0; cursor:pointer; }
  #activity::before { content:"▾"; }
  #activity[aria-expanded=false]::before { content:"▸"; }
  #v-home.compact #logCard { flex:none; }
  #v-home.compact #accCard { flex:1; max-height:none; }
  #v-home.compact .tools, #v-home.compact #log { display:none; }
  .tools { display:flex; flex-wrap:wrap; align-items:center; gap:6px; }
  .tools input, .tools select { min-width:0; font-family:inherit; color:var(--fg);
          border:1px solid var(--border); border-radius:0; }
  .tools input { background:var(--card); flex:1 1 100%; font-size:16px; padding:6px 10px; appearance:none; }
  .tools input::placeholder { color:var(--faint); }
  .tools input:focus { outline:1px solid var(--edge); }
  .tools select { background:var(--bg); color-scheme:dark; flex:1 1 auto; font-size:13px; padding:6px 10px; text-overflow:ellipsis; }
  .chip { font-family:inherit; font-size:13px; color:var(--fg); background:var(--bg); border:1px solid var(--border);
          border-radius:0; padding:6px 14px; white-space:nowrap; }
  .chip:active { background:var(--hover); }
  #log { flex:1; margin-top:6px; font-size:12.5px; line-height:1.55; }
  #log .t { display:inline-block; min-width:4.6em; } #log .lvl { display:inline-block; min-width:6.4em; }
  #log .l { padding:2px 0 2px 2px; word-break:break-word; }
  #log .l:active { background:var(--select); }
  #log .t { color:var(--faint); } #log .nm { color:var(--cyan); }
  #log .day { color:var(--faint); text-align:center; margin:6px 0 2px; font-size:11px; }
  .lv-success { color:#34d399; } .lv-info { color:var(--blue); } .lv-warning { color:var(--warn); }
  .lv-error { color:var(--red); } .lv-retry { color:var(--accent); } .m-error { color:#fca5a5; }
  mark { background:#5a5a5a; color:inherit; }
  .grid { display:grid; grid-template-columns:1fr 1fr; gap:8px; flex:none; }
  .stat { background:var(--card); border:1px solid var(--edge); padding:10px 12px; }
  .stat .v { font-size:21px; }
  .stat .k { font-size:12px; margin-top:1px; } .stat .s { font-size:11px; color:var(--dim); }
  .stat { min-width:0; color:var(--dim); overflow-wrap:anywhere; }
  .stat svg { display:block; width:100%; height:30px; margin-top:5px; border-bottom:1px solid var(--border); }
  .report { display:flex; flex-direction:column; gap:12px; }
  .report > * { flex:none; }
  .data { background:var(--card); overflow-x:auto; border:1px solid var(--edge); }
  table { width:100%; border-collapse:collapse; text-align:center; white-space:nowrap; }
  th, td { padding:7px 9px; }
  th:first-child, td:first-child { text-align:left; }
  th { background:white; color:black; }
  tr.good { color:var(--good); }
  tr.idle { color:var(--dim); }
  tr.warn { color:var(--warn); }
  .gamecol,.pidcol { display:none; }
  @media(min-width:760px) {
    .grid { grid-template-columns:repeat(4,minmax(0,1fr)); }
    #monitor { grid-template-columns:repeat(3,minmax(0,1fr)); }
    .stat .v { font-size:23px; }
    .stat .k { font-size:14px; }
    .stat .s { font-size:12px; }
    body { padding-left:24px; padding-right:24px; padding-top:calc(14px + env(safe-area-inset-top)); }
    header { padding-bottom:14px; }
    /* accounts take the height they need (scrolling past ~60%), activity gets the rest */
    #accCard { flex:0 1 auto; max-height:62%; }
    /* columns share the full width instead of leaving a gap on the right */
    .thead, .acc .top { display:grid; grid-template-columns:40px minmax(120px,1.3fr) minmax(160px,2.4fr) 100px 80px 70px;
                         gap:0; font-size:14px; height:34px; }
    .thead,.acc { padding:0; border:0; }
    .thead .ck,.acc .ck,.thead .rt,.acc .rt,.thead .on,.acc .on { width:auto; text-align:center; }
    .gamecol,.pidcol { display:block; }
    .gamecol,.thead .n,.acc .n { padding:0 4px; white-space:nowrap; text-overflow:ellipsis; overflow:hidden; }
    .pidcol { text-align:center; }
    .acts { margin:0; padding:4px 10px 8px; }
    #logCard { padding:6px 12px; }
    .activity-head { flex-direction:row; align-items:center; justify-content:space-between; min-height:30px; }
    .tools { flex-wrap:nowrap; gap:8px; }
    .tools input { flex:none; width:164px; height:26px; font-size:12px; }
    .tools select { flex:none; width:116px; height:30px; padding:4px 6px; }
    .tools .chip { height:30px; padding:0 10px; }
    .acc .meta { display:none; }
    .tabs button { flex:none; padding:8px 22px; }
    .ctl .btn { flex:none; padding:8px 16px; }
  }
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
  .btn.go { color:var(--good); }
  .btn.halt { color:var(--bad); }
  .btn.danger { color:var(--bad); }
  @media(min-width:960px) {
    body.control #v-home.on { display:grid; grid-template-columns:minmax(0,1fr) 160px; grid-template-rows:minmax(0,2fr) minmax(0,1fr); }
    body.control #v-home.on.compact { grid-template-rows:minmax(0,1fr) auto; }
    body.control .ctl { grid-area:1 / 2 / 3 / 3; flex-direction:column; }
    .ctl .btn { flex:none; }
  }
  button,select,.acc.can { cursor:pointer; }
  .chip:hover,.btn:hover,.tools select:hover,.tabs button:not(.on):hover { background:var(--hover); }
  .acc.open { background:var(--select); }
  .acts { display:flex; gap:6px; margin:8px 0 2px; }
  .acts .btn { padding:7px 4px; font-size:13px; }
  #toast { position:fixed; left:50%; bottom:calc(24px + env(safe-area-inset-bottom)); transform:translateX(-50%);
           background:var(--select); color:#fff; padding:7px 14px;
           opacity:0; transition:opacity .2s; pointer-events:none; }
  /* pairing screen: covers the dashboard until this browser is paired with a PC */
  #pair { position:fixed; inset:0; z-index:5; background:var(--bg); overflow-y:auto; display:none;
          flex-direction:column; padding:calc(12px + env(safe-area-inset-top)) 16px calc(24px + env(safe-area-inset-bottom)); }
  body.pairing #pair { display:flex; }
  .ptop, .pcard, .pfoot { width:100%; max-width:480px; margin-left:auto; margin-right:auto; }
  .ptop { display:flex; align-items:center; gap:10px; padding:4px 0 16px; }
  .ptop img { width:30px; height:30px; border-radius:6px; }
  .ptop h1 { font-size:17px; margin:0; flex:1; }
  .ptop h1 span { color:var(--dim); }
  .pcard { background:var(--card); border:1px solid var(--edge); padding:22px 20px 20px; }
  .pcard h2 { font-size:23px; margin:0 0 4px; }
  .steps { list-style:none; counter-reset:step; margin:0 0 20px; padding:0; }
  .steps li { counter-increment:step; display:flex; gap:12px; align-items:flex-start; padding:10px 0;
              border-top:1px solid var(--row); color:#d6d6d6; font-size:14px; line-height:1.45; }
  .steps li:first-child { border-top:0; padding-top:2px; }
  .steps li::before { content:counter(step); flex:none; width:22px; height:22px; margin-top:-1px; display:flex;
                      align-items:center; justify-content:center; background:#fff; color:#111;
                      font-size:12px; }
  .codebox { display:flex; align-items:center; justify-content:center; gap:6px; margin:0 0 12px; }
  .codebox input { flex:1 1 0; min-width:0; max-width:44px; height:54px; padding:0; text-align:center;
                   font-family:inherit; font-size:22px; line-height:1; text-transform:uppercase;
                   color:var(--fg); background:var(--field); border:1px solid var(--field);
                   border-bottom:2px solid var(--edge); border-radius:0; outline:none; caret-color:#fff; }
  .codebox input:focus { border-color:#a0a0a0; }
  .codebox input.full { border-bottom-color:var(--good); }
  .codebox .dash { color:var(--faint); flex:none; }
  .asname { text-align:center; color:var(--dim); font-size:13px; margin:0 0 14px; }
  .asname b { color:var(--fg); }
  .linkbtn { background:none; border:0; padding:0 0 0 6px; color:var(--accent); font:inherit; cursor:pointer;
             text-decoration:underline; }
  #pname { display:none; width:100%; margin:0 0 14px; font-family:inherit; font-size:16px; color:var(--fg);
           background:var(--field); border:1px solid #a0a0a0; border-radius:0; outline:none; padding:11px 12px; }
  body.renaming #pname { display:block; } body.renaming .asname { display:none; }
  #pgo { display:block; width:100%; font-family:inherit; font-size:15px; color:#111;
        background:#e6e6e6; border:1px solid #e6e6e6; border-radius:0; padding:13px; cursor:pointer; }
  #pgo:disabled { background:var(--field); border-color:var(--field); color:var(--faint); cursor:default; }
  #pstat { display:none; margin:14px 0 0; padding:10px 12px; background:var(--row); border-left:3px solid var(--select);
           color:#e0e0e0; font-size:14px; line-height:1.45; }
  #pstat.on { display:block; }
  #pstat.err { border-left-color:var(--bad); color:#ffb4b4; }
  .sas { font-size:32px; line-height:1.2; letter-spacing:.12em;
         color:var(--good); margin:8px 0 2px; text-align:center; }
  .pfoot { margin-top:16px; color:var(--faint); font-size:13px; }
  .pfoot p { margin:0 0 10px; }
  .pfoot a { color:var(--accent); }
  .pfoot summary { cursor:pointer; color:var(--dim); }
  .pfoot details p { margin:8px 0 0; line-height:1.55; font-size:12.5px; }
  .unpair { margin:4px 2px 0; align-self:flex-start; }
  .gear { width:1.1em; height:1.1em; vertical-align:-.2em; fill:none; stroke:currentColor; stroke-width:2;
          stroke-linecap:round; stroke-linejoin:round; }
  /* one weight everywhere: no bold, only sizes differ (headings, <b>, buttons included) */
  *, *::before { font-weight:400 !important; }
</style></head>
<body>
<div id="pair">
  <div class="ptop"><img src="__ICON_URL__" alt=""><h1>NeverIdle <span>Remote</span></h1></div>
  <div class="pcard">
    <h2>Pair Device</h2>
    <ol class="steps">
      <li><span>Open Settings → Pair Device.</span></li>
      <li><span>Scan the QR code or enter the code below.</span></li>
    </ol>
    <div class="codebox" id="pcode"><input aria-label="Character 1" maxlength="8" autocomplete="one-time-code" autocapitalize="characters" spellcheck="false"><input aria-label="Character 2" maxlength="8" autocomplete="off" autocapitalize="characters" spellcheck="false"><input aria-label="Character 3" maxlength="8" autocomplete="off" autocapitalize="characters" spellcheck="false"><input aria-label="Character 4" maxlength="8" autocomplete="off" autocapitalize="characters" spellcheck="false"><span class="dash">–</span><input aria-label="Character 5" maxlength="8" autocomplete="off" autocapitalize="characters" spellcheck="false"><input aria-label="Character 6" maxlength="8" autocomplete="off" autocapitalize="characters" spellcheck="false"><input aria-label="Character 7" maxlength="8" autocomplete="off" autocapitalize="characters" spellcheck="false"><input aria-label="Character 8" maxlength="8" autocomplete="off" autocapitalize="characters" spellcheck="false"></div>
    <div class="asname">Device name <b id="pshown"></b><button class="linkbtn" id="rename">Rename</button></div>
    <input id="pname" maxlength="40" autocomplete="off" placeholder="Name this device">
    <button class="go" id="pgo" disabled>Connect</button>
    <div id="pstat"></div>
  </div>
  <div class="pfoot">
    <p>No NeverIdle yet? <a href="https://github.com/vsajinu/NeverIdle/releases/latest" target="_blank" rel="noopener">Download here</a></p>
    <details><summary>How is this kept private?</summary>
      <p>When you pair, your phone and PC agree on a secret key that never leaves them. The server in between only
         forwards scrambled data: it can tell when your PC is online, but not what is sent. Account cookies never
         leave your PC. Remove a device any time in Settings → Devices.</p></details>
  </div>
</div>
<header><img src="__ICON_URL__" alt=""><h1>NeverIdle <span>Remote</span></h1><span id="state" class="pill">…</span></header>
<div id="msg"></div>
<div class="tabs"><button class="on" data-v="home">Home</button><button data-v="stats">Statistics</button><button data-v="monitor">Monitor</button></div>

<div class="view on" id="v-home">
  <div class="ctl">
    <button class="btn go" id="run">▶ Start</button>
    <button class="btn" id="rjall">↻ Rejoin All</button>
    <button class="btn danger" id="clall">✕ Close All</button>
  </div>
  <div class="card" id="accCard">
    <div class="thead"><span class="ck"></span><span class="n">Username</span><span class="gamecol">Game</span><span class="rt">Runtime</span><span class="pidcol">PID</span><span class="on">Online</span></div>
    <div class="scroll" id="accs"><div class="empty">Loading…</div></div>
  </div>
  <div class="card" id="logCard">
    <div class="activity-head">
      <button class="title" id="activity" aria-expanded="true" aria-controls="log tools">ACTIVITY <span class="sub" id="logcnt"></span></button>
      <div class="tools" id="tools">
        <input id="q" type="search" aria-label="Search Events" placeholder="Search Events…" autocomplete="off">
        <select id="who" aria-label="Filter by account"><option value="*">All Accounts</option></select>
        <button class="chip ctlonly" id="clr">Clear</button>
      </div>
    </div>
    <div class="scroll" id="log"><div class="empty">No activity yet.</div></div>
  </div>
</div>

<div class="view" id="v-stats">
  <div class="scroll report">
    <div class="grid" id="stats"></div>
    <div class="data" id="srows"></div>
    <button class="chip unpair" id="unpair">Unpair This Device</button>
  </div>
</div>
<div class="view" id="v-monitor">
  <div class="scroll report">
    <div class="grid" id="monitor"></div>
    <div class="data" id="clients"></div>
  </div>
</div>
<div id="bar"><span class="d">●</span><span id="bartext">Connecting…</span></div>
<div id="toast">Copied</div>

<script>
(async () => {
if (location.protocol !== 'https:' || !window.isSecureContext || !crypto.subtle) {
  document.body.textContent = 'Open Remote over HTTPS.';
  return;
}
setInterval(() => { if (ws && ws.readyState === 1) ws.send('ping'); }, 25000);
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let since = 0, boot = '', cleared = '', failed = 0, logs = [], query = '', who = '*';

// ---- Pairing and the encrypted link ----
// The desktop verifies a one-time code proof before issuing a view-only key.
// Older desktops still require a manual number comparison.
const te = new TextEncoder(), td = new TextDecoder();
const b64e = u8 => { let s = ''; for (const c of u8) s += String.fromCharCode(c);
                     return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); };
const b64d = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4)),
                                  c => c.charCodeAt(0));
const cat = (...a) => { const o = new Uint8Array(a.reduce((n, x) => n + x.length, 0)); let i = 0;
                        for (const x of a) { o.set(x, i); i += x.length; } return o; };
const sha = async u8 => new Uint8Array(await crypto.subtle.digest('SHA-256', u8));
async function hkdf(secret, salt, info, n) {
  const k = await crypto.subtle.importKey('raw', secret, 'HKDF', false, ['deriveBits']);
  return new Uint8Array(await crypto.subtle.deriveBits({name: 'HKDF', hash: 'SHA-256', salt, info: te.encode(info)}, k, n * 8));
}
const ALPHA = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const cleanCode = s => s.toUpperCase().split('').filter(c => ALPHA.includes(c)).join('').slice(0, 8);
const wsBase = 'wss://' + location.host + '/ws?';
const db = await new Promise((resolve, reject) => {
  const req = indexedDB.open('NeverIdle', 1);
  req.onupgradeneeded = () => req.result.createObjectStore('devices');
  req.onsuccess = () => resolve(req.result);
  req.onerror = req.onblocked = () => reject(new Error('Storage unavailable'));
});
function deviceStore(operation) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction('devices', 'readwrite');
    const req = operation(tx.objectStore('devices'));
    tx.oncomplete = () => resolve(req.result);
    tx.onabort = () => reject(tx.error);
  });
}
async function saveDevice({room, dev, pc}, raw) {
  const key = await crypto.subtle.importKey('raw', raw, 'AES-GCM', false, ['encrypt', 'decrypt']);
  const record = {room, dev, pc, key};
  await deviceStore(store => store.put(record, 'current'));
  return record;
}
let paired = await deviceStore(store => store.get('current'));
let legacy = localStorage.getItem('niPair');
if (legacy !== null) {
  if (!paired) {
    try {
      const old = JSON.parse(legacy);
      paired = await saveDevice(old, b64d(old.key));
    } catch { /* Invalid legacy data requires pairing again. */ }
  }
  localStorage.removeItem('niPair');
  legacy = null;
}
const hp = new URLSearchParams(location.hash.slice(1));
const qrCode = cleanCode(hp.get('pair') || '');
if (location.hash) history.replaceState(null, '', location.pathname);

const windows = /Windows/.test(navigator.userAgent);
const pcName = hp.get('pc') || (paired && paired.pc);
function deviceName() {
  if (windows) return pcName || 'PC name (automatic)';
  const u = navigator.userAgent;
  const os = /iPhone/.test(u) ? 'iPhone' : /iPad/.test(u) || (/Macintosh/.test(u) && navigator.maxTouchPoints > 1) ? 'iPad'
           : /Android/.test(u) ? 'Android' : /Mac/.test(u) ? 'Mac' : /Linux/.test(u) ? 'Linux' : 'Device';
  const br = /Edg/.test(u) ? 'Edge' : /SamsungBrowser/.test(u) ? 'Samsung Internet' : /OPR\//.test(u) ? 'Opera'
           : /Firefox|FxiOS/.test(u) ? 'Firefox' : /Chrome|CriOS/.test(u) ? 'Chrome' : /Safari/.test(u) ? 'Safari' : 'Browser';
  return os + ' · ' + br;
}
function pstat(html, err) {
  $('pstat').innerHTML = html; $('pstat').className = (html ? 'on' : '') + (err ? ' err' : '');
}
const boxes = [...document.querySelectorAll('#pcode input')];
const codeVal = () => boxes.map(b => b.value).join('');
function updateGo() {
  boxes.forEach(b => b.classList.toggle('full', !!b.value));
  $('pgo').disabled = codeVal().length !== 8;
}
function setCode(text, from = 0) {
  const c = (codeVal().slice(0, from) + cleanCode(text)).slice(0, 8);
  boxes.forEach((b, i) => b.value = c[i] || '');
  updateGo();
  const next = boxes[Math.min(c.length, 7)]; if (next && document.activeElement && boxes.includes(document.activeElement)) next.focus();
}
boxes.forEach((b, i) => {
  b.oninput = () => {
    const c = cleanCode(b.value);
    if (c.length > 1) { setCode(c, i); return; }       // typed fast, or the phone filled it in
    b.value = c; updateGo();
    if (c && i < 7) boxes[i + 1].focus();
  };
  b.onkeydown = e => {
    if (e.key === 'Backspace' && !b.value && i > 0) { e.preventDefault(); boxes[i - 1].value = ''; boxes[i - 1].focus(); updateGo(); }
    else if (e.key === 'ArrowLeft' && i > 0) boxes[i - 1].focus();
    else if (e.key === 'ArrowRight' && i < 7) boxes[i + 1].focus();
    else if (e.key === 'Enter' && !$('pgo').disabled) startPair();
  };
  b.onpaste = e => {                                   // a whole code pasted anywhere fills every box
    e.preventDefault();
    const c = cleanCode((e.clipboardData || window.clipboardData).getData('text'));
    setCode(c, c.length >= 8 ? 0 : i);
  };
  b.onfocus = () => b.select();
});
const myName = () => ($('pname').value.trim() || deviceName()).slice(0, 40);
$('rename').onclick = () => { document.body.classList.add('renaming'); $('pname').focus(); $('pname').select(); };
$('pname').oninput = () => { $('pshown').textContent = myName(); };
$('pname').onkeydown = e => { if (e.key === 'Enter') { document.body.classList.remove('renaming'); $('pname').oninput(); } };
$('pname').onblur = () => { document.body.classList.remove('renaming'); $('pname').oninput(); };
function showPair(msg, err) {
  document.body.classList.add('pairing');
  $('pname').placeholder = deviceName();
  $('pshown').textContent = myName();
  if (qrCode && !codeVal()) setCode(qrCode);
  updateGo();
  pstat(msg ? esc(msg) : '', err);
  if (!qrCode && boxes[0] && !msg) boxes[0].focus();
}
$('pgo').onclick = () => startPair();

let pairWs = null;
async function startPair() {
  const code = codeVal();
  if (code.length !== 8) return;
  if (!window.isSecureContext || !crypto.subtle) { pstat('This page has to be opened over https.', true); return; }
  const usePcName = windows && !$('pname').value.trim();
  const name = usePcName ? 'Windows PC' : myName();
  $('pgo').disabled = true; pstat('Connecting…');
  if (pairWs) pairWs.close();
  const kp = await crypto.subtle.generateKey({name: 'ECDH', namedCurve: 'P-256'}, false, ['deriveBits']);
  const myPub = new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey));
  const myNonce = crypto.getRandomValues(new Uint8Array(16));
  const lookup = Array.from(await sha(te.encode(code)), b => b.toString(16).padStart(2, '0')).join('');
  const sock = pairWs = new WebSocket(wsBase + 'pair=' + lookup);
  let pc = null, over = false;
  const fail = msg => { if (over) return; over = true; pstat(esc(msg), true); updateGo(); try { sock.close(); } catch (e) {} };
  const sendP = o => sock.send('p.' + b64e(te.encode(JSON.stringify(o))));
  sock.onmessage = async e => {
    if (typeof e.data !== 'string' || e.data === 'pong' || over) return;
    if (e.data[0] === '{') {
      let m; try { m = JSON.parse(e.data); } catch (x) { return; }
      if (m.sys === 'pair' && !m.ok) fail(m.error || "That code didn't work.");
      else if (m.sys === 'pair') { pstat('Connected. Making a secure link…');
                                   sendP({t: 'hello', name, usePcName, commit: b64e(await sha(cat(myPub, myNonce)))}); }
      else if (m.sys === 'pc' && !m.online) fail('The PC went offline. Try again.');
      return;
    }
    if (!e.data.startsWith('p.')) return;
    let m; try { m = JSON.parse(td.decode(b64d(e.data.slice(2)))); } catch (x) { return; }
    try {
      if (m.t === 'pc' && !pc) {
        pc = m;
        const pcPub = b64d(m.pub);
        const pcKey = await crypto.subtle.importKey('raw', pcPub, {name: 'ECDH', namedCurve: 'P-256'}, false, []);
        const shared = new Uint8Array(await crypto.subtle.deriveBits({name: 'ECDH', public: pcKey}, kp.privateKey, 256));
        const salt = await sha(cat(te.encode('neveridle-pair|' + code), myPub, pcPub, myNonce, b64d(m.nonce)));
        pc.key = await hkdf(shared, salt, 'neveridle device key', 32);
        const proofKey = await crypto.subtle.importKey('raw', pc.key, {name:'HMAC', hash:'SHA-256'}, false, ['sign']);
        const proof = await crypto.subtle.sign('HMAC', proofKey, te.encode('neveridle pair client'));
        sendP({t:'reveal', pub:b64e(myPub), nonce:b64e(myNonce), proof:b64e(new Uint8Array(proof))});
        if (m.proof) { pstat('Connecting…'); return; }
        const c = await hkdf(shared, salt, 'neveridle check code', 4);
        const n = String((((c[0] << 24) >>> 0) + (c[1] << 16) + (c[2] << 8) + c[3]) % 1000000).padStart(6, '0');
        pstat(`Click <b>Approve</b> on your PC if it shows this check code:<div class="sas">${n.slice(0, 3)} ${n.slice(3)}</div>`);
      } else if (m.t === 'ok' && pc && pc.key) {
        // the PC proves it has the same key: a relay in the middle couldn't make this
        const hk = await crypto.subtle.importKey('raw', pc.key, {name: 'HMAC', hash: 'SHA-256'}, false, ['verify']);
        if (!await crypto.subtle.verify('HMAC', hk, b64d(m.mac), te.encode('ok|' + m.room + '|' + m.dev))) {
          fail('Something went wrong. Make a new code and try again.'); return;
        }
        over = true; sock.close();
        try {
          paired = await saveDevice({room: m.room, dev: m.dev, pc: String(m.pc || 'PC')}, pc.key);
        } catch {
          pstat('Cannot save pairing. Allow site storage and pair again.', true);
          updateGo(); return;
        } finally { pc.key.fill(0); pc = null; }
        aesKey = null; logs = []; since = 0; boot = ''; cleared = ''; renderLog(true);
        document.body.classList.remove('pairing');
        connect();
      } else if (m.t === 'denied') fail('The PC said no.');
      else if (m.t === 'bad') fail('Something went wrong. Make a new code and try again.');
    } catch (x) { fail('Something went wrong. Make a new code and try again.'); }
  };
  sock.onclose = () => fail('Lost the connection. Try again.');
}

let ws = null, aesKey = null, pcOnline = false, pending = new Map();
const aad = dir => ({additionalData: te.encode('neveridle|' + paired.room + '|' + paired.dev + '|' + dir)});
async function seal(obj) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({name: 'AES-GCM', iv, ...aad('p2c')}, aesKey, te.encode(JSON.stringify(obj))));
  return paired.dev + '.' + b64e(cat(iv, ct));
}
async function open_(text) {
  const raw = b64d(text);
  const pt = await crypto.subtle.decrypt({name: 'AES-GCM', iv: raw.slice(0, 12), ...aad('c2p')}, aesKey, raw.slice(12));
  return JSON.parse(td.decode(pt));
}
function unpair(msg) {
  paired = null; aesKey = null; pcOnline = false;
  deviceStore(store => store.delete('current')).catch(() =>
    pstat('Could not clear pairing. Clear site data and revoke this device on the PC.', true));
  if (ws) { const w = ws; ws = null; w.onclose = null; w.close(); }
  showPair(msg, !!msg);
}
async function connect() {
  if (!paired) { showPair(); return; }
  if (!window.isSecureContext || !crypto.subtle) { showMsg('This page has to be opened over https.'); return; }
  try {
    aesKey = paired.key;
    if (!(aesKey instanceof CryptoKey) || aesKey.extractable) throw new Error('Invalid key');
  } catch (e) { unpair('This pairing is broken. Pair again.'); return; }
  if (ws && ws.readyState <= 1) return;
  const sock = ws = new WebSocket(wsBase + 'room=' + encodeURIComponent(paired.room));
  sock.onmessage = async e => {
    if (typeof e.data !== 'string' || e.data === 'pong') return;
    if (e.data === 'revoked') { unpair('This device was removed on your PC. Pair it again.'); return; }
    if (e.data[0] === '{') {            // from the relay itself (not encrypted): is the PC there?
      let m; try { m = JSON.parse(e.data); } catch (x) { return; }
      if (m.sys === 'pc') { pcOnline = !!m.online; if (pcOnline) { failed = 0; tick(); } else offline(); }
      return;
    }
    let m; try { m = await open_(e.data); } catch (x) { return; }   // not from our PC: ignore
    const done = pending.get(m.id); if (done) { pending.delete(m.id); done(m); }
  };
  sock.onclose = () => {
    if (ws !== sock) return;
    pcOnline = false; ws = null;
    for (const done of pending.values()) done(null); pending.clear();
    if (!document.hidden) setTimeout(connect, 2500);
  };
}
function offline() {
  showMsg(`${paired ? paired.pc : 'Your PC'} isn't connected. Is NeverIdle open with Remote on?`);
  $('bartext').textContent = 'Offline'; $('bar').className = '';
  $('state').textContent = '○ Offline'; $('state').className = 'pill';
}
// one encrypted request to the PC; resolves to {status, body}, or null if there's no answer
async function api(op, args) {
  if (!ws || ws.readyState !== 1 || !pcOnline) return null;
  const id = b64e(crypto.getRandomValues(new Uint8Array(12)));
  const frame = await seal({id, ts: Date.now() / 1000, op, ...args});
  return new Promise(resolve => {
    const t = setTimeout(() => { pending.delete(id); resolve(null); }, 15000);
    pending.set(id, m => { clearTimeout(t); resolve(m); });
    try { ws.send(frame); } catch (e) { pending.delete(id); clearTimeout(t); resolve(null); }
  });
}
$('unpair').onclick = () => confirm('Unpair this device? You can pair it again with a new code from the PC.') && unpair();

document.querySelectorAll('.tabs button').forEach(b => b.onclick = () => {
  document.querySelectorAll('.tabs button').forEach(x => x.classList.toggle('on', x === b));
  document.querySelectorAll('.view').forEach(v => v.classList.toggle('on', v.id === 'v-' + b.dataset.v));
  if (b.dataset.v === 'monitor') { renderMonitor(null); tick(); }
});
$('activity').onclick = () => {
  const compact = $('v-home').classList.toggle('compact');
  $('activity').setAttribute('aria-expanded', String(!compact));
  if (!compact) $('log').scrollTop = $('log').scrollHeight;
};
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
const GEAR = '<svg class="gear" viewBox="0 0 24 24" aria-hidden="true"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/></svg>';   // the same outline gear as the app's settings button
function line(l) {
  const tag = l.label ? '● ' + l.label : '';   // plain lines: no dot or label
  return `<div class="l" data-id="${l.id}"><span class="t">${l.time}</span> <span class="lvl lv-${l.lv}">${tag}</span>` +
         (l.name ? `<span class="nm">${hl(l.name)}</span>  ` : '') + `<span class="${l.lv === 'error' ? 'm-error' : ''}">${hl(l.m).replace(/⚙\uFE0F?/g, GEAR)}</span></div>`;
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
    <div class="acc ${esc(a.tag || 'idle')}${control ? ' can' : ''}${control && a.id === openAcc ? ' open' : ''}" data-id="${esc(a.id)}">
      <div class="top"><span class="ck">${a.enabled ? '✓' : ''}</span><span class="n">${esc(a.name)}</span>
      <span class="gamecol">${esc(a.game)}</span>
      <span class="rt">${esc(a.runtime)}</span><span class="pidcol">${esc(a.pid || '')}</span><span class="on"><span class="dot ${a.presence}"></span></span></div>
      <div class="meta">${esc(a.game)}${a.pid ? ' · PID ' + a.pid : ''}</div>` +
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
function table(headers, rows) {
  const cells = (values, tag) => values.map(v => '<' + tag + '>' + esc(v) + '</' + tag + '>').join('');
  return '<table><thead><tr>' + cells(headers, 'th') + '</tr></thead><tbody>' +
    rows.map(([tag, values]) => '<tr class="' + esc(tag) + '">' + cells(values, 'td') + '</tr>').join('') +
    '</tbody></table>';
}
function card(label, value, detail, graph = '') {
  return '<div class="stat"><div class="v">' + esc(value) + '</div><div class="k">' + esc(label) +
    '</div><div class="s">' + esc(detail) + '</div>' + graph + '</div>';
}
function renderStats(d) {
  const details = ['play','last','longest'];
  $('stats').innerHTML = d.stats.map(s => card(s.label, s.value,
    details.includes(s.key) && !['never','—'].includes(s.value) ? s.sub : '')).join('');
  $('srows').innerHTML = table(['Username','Session','Today','Rejoins','Failed','Uptime','Last Disconnect','Longest','Avg Recovery'],
    d.stats_rows.map(r => [r.in_game ? 'good' : 'idle', [r.name,r.session,r.play,r.ok,r.fail,r.uptime,r.last,r.longest,r.rec]]));
}
function graph(values, percent) {
  if (!values) return '';
  const max = percent ? 100 : Math.max(1, ...values);
  const points = values.map((v,i) => (90 - values.length + i) + ',' + (29 - 28 * Math.min(1, v/max)));
  return '<svg viewBox="0 0 89 30" preserveAspectRatio="none" aria-hidden="true">' +
    '<polyline fill="none" stroke="currentColor" vector-effect="non-scaling-stroke" stroke-width="1.5" points="' +
    points.join(' ') + '"/></svg>';
}
function renderMonitor(m) {
  if (!m) {
    $('monitor').textContent = m === null ? 'Measuring…' : 'Update NeverIdle on your PC to use Monitor.';
    $('clients').hidden = true;
    return;
  }
  const labels = {clients:'Roblox Windows',cpu:'CPU, All Clients',mem:'Memory, All Clients',
                  commit:'Commit, All Clients',gpu:'GPU, All Clients',io:'Read + Write'};
  $('monitor').innerHTML = Object.entries(labels).map(([k,label]) =>
    card(label, ...m.values[k], graph(m.history[k], k === 'cpu' || k === 'gpu'))).join('');
  $('clients').hidden = false;
  $('clients').innerHTML = table(['Account','State','PID','CPU','Memory','Commit','GPU','GPU Mem','Read','Write','Up'],
    m.rows.length ? m.rows : [['idle',['No Roblox windows open']]]);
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
    const r = await api('cmd', {cmd, acc: id || ''});
    if (!r) throw new Error('no answer');
    toast(r.status === 200 ? label : ((r.body || {}).error || "Didn't work"));
  } catch (e) { toast("Can't reach the PC"); }
  busy = false; tick();
}
const nameOf = id => (accounts.find(a => a.id === id) || {}).name || 'this account';
$('run').onclick = () => running ? (confirm('Stop auto-rejoin?') && send('stop', '', 'Stopping…')) : send('start', '', 'Starting…');
$('rjall').onclick = () => confirm('Rejoin every enabled account?') && send('rejoin_all', '', 'Rejoining all…');
$('clall').onclick = () => confirm('Close ALL Roblox windows?' + (running ? ' Auto-rejoin will be stopped too.' : '')) &&
                           send('close_all', '', 'Closing all…');
$('clr').onclick = () => send('clear_logs', '', 'Logs cleared');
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
    if (!pcOnline) return;
    const monitor = !document.hidden && $('v-monitor').classList.contains('on');
    const r = await api('state', {since, boot, cleared, monitor});
    if (!r || r.status !== 200) throw new Error('bad response');
    const d = r.body;
    failed = 0; $('msg').style.display = 'none';
    $('state').textContent = paired.pc;
    $('state').className = 'pill' + (d.running ? ' live' : '');
    $('bartext').textContent = d.running ? 'Live' : 'Idle'; $('bar').className = d.running ? 'live' : '';
    renderControls(d);
    renderAccounts(d);
    renderStats(d);
    if (monitor && $('v-monitor').classList.contains('on')) renderMonitor(d.monitor);
    if (d.reset) { logs = []; renderLog(true); }
    addLogs(d.logs);
    since = d.last; boot = d.boot; cleared = String(d.cleared);
  } catch (e) {
    if (++failed >= 2) showMsg("The PC isn't answering. Is NeverIdle still open?");
  } finally { ticking = false; }
}
function showMsg(t) { $('msg').textContent = t; $('msg').style.display = 'block'; }
if (hp.has('stats')) document.querySelector('[data-v=stats]').click();
if (qrCode || !paired) showPair(); else connect();
setInterval(tick, 2000);
document.addEventListener('visibilitychange', () => { if (!document.hidden && paired) { connect(); tick(); } });
})().catch(() => { document.body.textContent = 'Remote could not start. Allow site storage and reload.'; });
</script>
</body></html>
""".replace("__ICON_URL__", "/icon.png?v=" + hashlib.sha256(ICON.read_bytes()).hexdigest()[:12])


script = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
HEADERS["Content-Security-Policy"] = HEADERS["Content-Security-Policy"].replace("__HASH__", digest)


if __name__ == "__main__":
    web.run_app(make_app(), host=os.environ.get("HOST", "0.0.0.0" if ON_RENDER else "127.0.0.1"), port=int(os.environ.get("PORT", "8080")))
