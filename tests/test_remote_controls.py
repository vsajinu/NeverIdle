import json
import threading
import time
import unittest
from unittest.mock import Mock

from desktop import rejoiner_gui as app


class RemoteControlTests(unittest.TestCase):
    def test_pairing_secret_matches_the_page(self):
        # computed by the page's own pairSecret() with WebCrypto
        self.assertEqual(app.WebView.pairing_secret("ABCD2345"), (
            "8F0A31093C6402CA4FFE4C426ADF353B0F4861CED30F9954D0F4781546C44932",
            "neveridle-pair-v2|af2d4a78ad326d1e11984403e0ee0b2a538a5a7cd85bef3c4c0689a32383fe8d"))

    def setUp(self):
        self.pc = Mock()
        self.pc.lock = threading.Lock()
        self.pc.cfg = {"web": app.remote_cfg({}), "hide_usernames": False,
                       "discord": app.discord_cfg({"webhook": "private-webhook"})}
        self.pc.snapshot_accounts.return_value = [
            dict(id=k, name=k, enabled=True, cookie="private-cookie", link_code="private-link")
            for k in ("a", "b")]
        self.pc.get_settings.return_value = app.DEFAULT_SETTINGS
        self.pc.stats_summary.return_value = {}, []
        self.pc.STATS_LABELS = []
        self.pc.shown_name.side_effect = str
        self.pc.game_server_label.return_value = "Game"
        self.pc.row_status.return_value = "Idle"
        self.pc.runtime_text.return_value = ""
        self.pc.display_pid.return_value = ""
        self.pc.bar.cget.return_value = "Idle"
        self.pc.presence = {}
        self.web = self.pc.web = app.WebView(self.pc, "https://example.org", "test")
        self.web.pair_send = Mock()
        self.web.pairing = dict(cid="one", stage="verified", until=time.time()+60,
                                key=bytes(32), name="Phone")
        self.dev = self.web.finish_pairing("one")

    def test_control_survives_reload_without_exposing_secrets(self):
        self.pc.cfg["web"] = app.remote_cfg(self.pc.cfg["web"])
        dev = self.web.device(self.dev["id"])
        status, data = self.web.handle({"op": "state"}, dev)
        self.assertEqual(status, 200)
        self.assertTrue(data["control"])
        self.assertNotIn("private-", json.dumps(data))

    def test_selected_launch_and_revoke(self):
        req = dict(op="cmd", id="launch", ts=time.time(), cmd="launch_selected", ids=["a", "b"])
        self.assertEqual(self.web.handle(req, self.dev)[0], 200)
        args = self.pc.post.call_args.args[1:]
        app.App.web_command(self.pc, *args)
        self.pc.rejoin_ids.assert_called_once_with(["a", "b"], remote=True)
        self.pc.cfg["web"]["devices"].clear()
        app.App.web_command(self.pc, *args)
        self.pc.rejoin_ids.assert_called_once()

    def test_current_requires_local_pin(self):
        options = dict(interval=30, gap=10, version="current", auto=False, tray=True)
        req = dict(op="cmd", id="pin", ts=time.time(), cmd="preferences", options=options)
        self.assertEqual(self.web.handle(req, self.dev)[0], 400)
        self.pc.get_settings.return_value = dict(app.DEFAULT_SETTINGS, roblox_current_build="version-0123456789abcdef")
        _, state = self.web.handle({"op": "state"}, self.dev)
        self.assertTrue(state["preferences"]["currentAvailable"])
        self.assertEqual(self.web.handle(dict(req, id="pinned"), self.dev)[0], 200)

    def test_custom_player_is_selected_locally(self):
        options = dict(interval=30, gap=10, version="custom", auto=False, tray=True)
        req = dict(op="cmd", id="choose", ts=time.time(), cmd="preferences", options=options)
        self.assertEqual(self.web.handle(req, self.dev)[0], 400)
        self.pc.get_settings.return_value = dict(app.DEFAULT_SETTINGS, roblox_player_path="private-path")
        _, state = self.web.handle({"op": "state"}, self.dev)
        self.assertTrue(state["preferences"]["customAvailable"])
        self.assertNotIn("private-path", json.dumps(state))
        self.assertEqual(self.web.handle(dict(req, id="configured"), self.dev)[0], 200)

    def test_restricted_device_and_invalid_selection(self):
        req = dict(op="cmd", id="kill", ts=time.time(), cmd="kill_selected", ids=["a"])
        self.assertEqual(self.web.handle(req, dict(self.dev, role="view"))[0], 403)
        for n, ids in enumerate([[], ["a", "a"], ["missing"], "a"]):
            self.assertEqual(self.web.handle(dict(req, id=str(n), ids=ids), self.dev)[0], 400)
        self.pc.post.assert_not_called()
