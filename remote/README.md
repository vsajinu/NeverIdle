# NeverIdle Remote server

`relay.py` is the whole server: it serves the Remote page (pairing screen + dashboard)
and passes end-to-end encrypted messages between NeverIdle on a PC and its paired phones.
It can't read them and stores nothing.

## Deploy on Render (free)

1. Push this repo to GitHub.
2. On [render.com](https://render.com): **New → Blueprint**, connect GitHub, pick this repo, **Apply**.
   `render.yaml` (repo root) sets everything up: Python, `remote/` folder, free plan, health check.
3. Render gives the site an address, normally `https://neveridle-remote.onrender.com`.
   If yours is different, put it in `REMOTE_RELAY` in `desktop/rejoiner_gui.py`.

The Render Blueprint uses `remote/` as the service root and enables automatic
deploys for changes in that folder. To verify a rollout, compare the live commit
in Render's Deploys tab with the latest GitHub commit that changed `remote/`.

**Free plan:** Render puts the server to sleep after 15 minutes with no traffic and
wakes it on the next visit (takes up to a minute). While a PC has Remote on, it pings every
20 s, which keeps it awake. The app waits up to a minute for it to wake.

## Run it locally

```
pip install -r requirements.txt
python relay.py        # internal listener on 127.0.0.1:8080  (PORT / HOST env vars)
```
Expose only an HTTPS reverse proxy with WebSocket support. Configure it to overwrite
X-Forwarded-Proto with the actual client scheme and block direct access to the backend.
Only then set TRUST_TLS_PROXY=1 on the relay. Render web services default to this setting and HOST=0.0.0.0
when Render supplies RENDER=true and RENDER_EXTERNAL_HOSTNAME. Only /healthz accepts plain HTTP without a trusted proxy.

The browser migrates old pairings to non-extractable AES keys in IndexedDB.
Allow site storage. Clearing it requires pairing again. Revoke lost devices on the PC.
Scripts served by this origin can still use the keys, so deploy only trusted code.
The same goes for pairing: the code protects against someone reading the relay's traffic, not
against a server that serves a changed page.

## How pairing works

1. Settings → Remote → **Pair Device** on the PC opens an 8-character code for 120 s
   (and a QR code for `https://<server>/#pair=CODE`; the part after `#` never reaches the server).
2. The page and PC send a lookup digest to the relay, made from the code with 600,000 rounds of
   PBKDF2 so the code can't quickly be guessed from it. The first connection consumes the code.
   Desktop versions before 1.2.10 used plain SHA-256: the page tries that second. Version 1.2.10
   and later can't pair through an older `relay.py`, so update the server first if you run your own.
3. The browser and PC derive a device key from ECDH P-256, both nonces and the one-time code.
4. Both sides verify an HMAC before completing pairing. The PC pairs the device with **Control**.
   Older desktop versions still ask you to compare the numbers and approve.

After that the phone talks to the PC's room: `<device id>.<AES-GCM frame>`. A removed
device gets `revoked` and goes back to the pairing screen. Previously restricted devices retain read-only access until you choose **Grant Control**
in **Devices**. Controllers keep access until removed. Only pair devices you trust.

Select multiple accounts in the dashboard to launch, toggle, or close them together.
The paired PC handles browser sign-in, cookie entry and removal confirmation.
Edit adjusts the FPS cap and positioning. Settings adjusts launch timing, and Discord
controls alert subscriptions. The chart button opens Monitor and Statistics.

## Limits

16 phones a room, 20 requests a second a phone, 16 KB a phone message,
20 pairing tries per address per 10 minutes, 5000 connected PCs, 1000 phones waiting for
an offline PC. On Render, 64 connections per address.
