# AltBloxer Remote server

`relay.py` is the whole server: it serves the Remote page (pairing screen + dashboard)
and passes end-to-end encrypted messages between AltBloxer on a PC and its paired phones.
It can't read them and stores nothing.

## Deploy on Render (free)

1. Push this repo to GitHub.
2. On [render.com](https://render.com): **New → Blueprint**, connect GitHub, pick this repo, **Apply**.
   `render.yaml` (repo root) sets everything up: Python, `remote/` folder, free plan, health check.
3. Render gives the site an address, normally `https://neveridle-remote.onrender.com`.
   If yours is different, put it in `REMOTE_RELAY` in `rejoiner_gui.py`.

Pushes to the repo redeploy it by itself (`autoDeploy`).

**Free plan:** Render puts the server to sleep after 15 minutes with no traffic and
wakes it on the next visit (takes up to a minute). While a PC has Remote on, it pings every
20 s, which keeps it awake. The app waits up to a minute for it to wake.

## Run it locally

```
pip install -r requirements.txt
python relay.py        # http://localhost:8080  (PORT / HOST env vars)
```
WebCrypto needs a secure page: `localhost` counts, a LAN address doesn't.

## How pairing works

1. Settings → Remote → **Pair Device** on the PC opens an 8-character code for 120 s
   (and a QR code for `https://<server>/#pair=CODE`; the part after `#` never reaches the server).
2. The phone enters it on the page; the server puts it through to that PC and forgets the code.
3. ECDH P-256, commit-then-reveal: the phone sends a hash of its key first, gets the PC's key,
   then reveals its own, so a server in the middle can't pick keys that make both check codes match.
4. Both screens show a 6-digit check code; the user clicks **Approve** on the PC.
5. The PC stores the device (its own AES-256-GCM key, role View only) and proves it has the
   same key with an HMAC; the phone keeps the key in this browser.

After that the phone talks to the PC's room: `<device id>.<AES-GCM frame>`. A removed
device gets `revoked` and goes back to the pairing screen. Roles: View only, or Control
(start/stop, rejoin, close accounts), set per device in **Devices**.

## Limits

16 phones a room, 20 requests a second a phone, 16 KB a phone message,
20 pairing tries per address per 10 minutes, 5000 rooms.
