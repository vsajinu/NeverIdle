import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from desktop import rejoiner_gui as app
from remote import relay


class SecurityTests(unittest.TestCase):
    def test_remote_migration(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({"web": {"token": "legacy-token", "devices": [
                {"id": "abc", "key": "legacy-key", "role": "control"}]}}))
            with patch.object(app, "CONFIG_PATH", path):
                web = app.load_config()["web"]
                self.assertEqual(web["token"], "legacy-token")
                self.assertEqual(web["devices"][0]["key"], "legacy-key")
                self.assertNotIn("legacy-", path.read_text())
                self.assertEqual(app.load_config()["web"], web)

    def test_unreadable_logins_are_backed_up_and_reset(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            original = {"accounts": [{"id": "a", "name": "Lost", "cookie": "dpapi:invalid"},
                                     {"id": "b", "name": "Kept", "cookie": "plain-cookie"}],
                        "web": {"enabled": True, "token": "dpapi:invalid", "relay": "https://example.org",
                                "devices": [{"id": "d", "key": "plain-key"}]},
                        "discord": {"webhook": "dpapi:invalid", "mention": "1"}}
            path.write_text(json.dumps(original))
            with patch.object(app, "CONFIG_PATH", path):
                cfg = app.load_config()
                names, parts, backup = cfg.pop("locked")
                self.assertEqual((names, len(parts)), (["Lost"], 2))
                self.assertEqual([a["name"] for a in cfg["accounts"]], ["Kept"])
                self.assertEqual((cfg["web"]["enabled"], cfg["web"]["devices"], cfg["web"]["relay"]),
                                 (False, [], "https://example.org"))
                self.assertEqual((cfg["discord"]["webhook"], cfg["discord"]["mention"]), ("", "1"))
                saved = json.loads(backup.read_text())
                self.assertEqual(saved["accounts"][0]["cookie"], "dpapi:invalid")
                self.assertEqual(saved["web"]["token"], "dpapi:invalid")
                self.assertEqual(app.decrypt_cookie(saved["accounts"][1]["cookie"]), "plain-cookie")
                self.assertNotIn("plain-", backup.read_text() + path.read_text())
                self.assertEqual(app.load_config(), cfg)  # the reset is saved: no second warning
                path.write_text(json.dumps(original))
                self.assertNotEqual(app.load_config()["locked"][2], backup)
                path.write_text(json.dumps(original))
                with patch.object(app, "back_up_locked_config", side_effect=PermissionError), \
                        self.assertRaises(PermissionError):
                    app.load_config()
                self.assertEqual(json.loads(path.read_text()), original)

    def test_relay_origin(self):
        self.assertEqual(app.relay_origin("https://example.org:443/"), "https://example.org:443")
        for url in ("http://example.org", "ws://example.org", "https://u@host",
                    "https://host/path", "https://host?x", "https://host:65536"):
            with self.assertRaises(ValueError):
                app.relay_origin(url)

    def test_existing_account_opens_one_visible_browser(self):
        with patch.object(app, "debug_browser") as setup, patch.object(app.subprocess, "Popen") as launch:
            setup.return_value.__enter__.return_value = (setup.return_value, ["chrome"])
            app.open_browser_as({"id": "test", "cookie": "dummy"})
            setup.assert_called_once_with(app.BROWSER_DIR / "test", headless=True)
            launch.assert_called_once_with(["chrome", "https://www.roblox.com/home"], close_fds=True)

    @unittest.skipUnless(app.find_browser(), "Chromium required")
    def test_browser_cleanup_and_persistence(self):
        launch = subprocess.Popen
        processes = []

        def track_setup(args, **kwargs):
            self.assertIn("--headless=new", args)
            proc = launch([args[0], "--disable-background-networking",
                           *args[1:]], **kwargs)
            processes.append(proc)
            return proc

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, \
                patch.object(app.subprocess, "Popen", track_setup):
            with app.debug_browser(Path(folder), headless=True) as (dt, args):
                self.assertNotIn("--headless=new", args)
                self.assertFalse(any("remote-debugging" in arg for arg in args))
                dt.call("Storage.setCookies", cookies=[dict(name="test", value="dummy",
                        domain=".example.org", path="/", secure=True, expires=time.time() + 600)])
            self.assertIsNotNone(processes[-1].poll())
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                with app.debug_browser(Path(folder), headless=True) as (dt, _):
                    self.assertIn("dummy", [c["value"] for c in dt.call("Storage.getCookies")["cookies"]])
                    raise RuntimeError("cancelled")
            self.assertIsNotNone(processes[-1].poll())


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def test_tls(self):
        async with TestClient(TestServer(relay.make_app())) as client:
            headers = {"X-Forwarded-Proto": "https"}
            with patch.dict(os.environ, TRUST_TLS_PROXY="0"):
                self.assertEqual((await client.get("/", headers=headers)).status, 403)
            with patch.dict(os.environ, TRUST_TLS_PROXY="1"):
                for path in ("/", "/ws"):
                    self.assertEqual((await client.get(path)).status, 403)
                self.assertEqual((await client.get("/healthz")).status, 200)
                page = await client.get("/", headers=headers)
                self.assertEqual(page.status, 200)
                self.assertIn("script-src 'sha256-", page.headers["Content-Security-Policy"])
