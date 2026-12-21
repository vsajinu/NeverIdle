import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from desktop import rejoiner_gui as app


class RejoinGuardTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app, "LOG_DIR", root))
        self.build = "version-0123456789abcdef"
        self.other = "version-123456789abcdef0"
        self.path = root / "1_20261221T175937Z_Player_ABCDE_last.log"
        self.path.write_text(f"updaterFullPath: C:/Versions/{self.other}/RobloxPlayerInstaller.exe\n"
                             "! Joining game\nuserid:42\n")
        self.settings = dict(app.DEFAULT_SETTINGS, roblox_version="current", roblox_current_build=self.build)
        self.acc = dict(id="a", name="Example", cookie="dummy", enabled=True, place_id=1)
        self.ui = Mock()
        self.ui.get_settings.return_value = self.settings
        self.engine = app.Engine(self.ui)
        self.st = self.engine.st("a")
        self.st["uid"] = 42
        self.pids = {1, 2, 3, 4, 5}
        self.exe = root / self.build / "RobloxPlayerBeta.exe"
        for name, value in [("custom_player", self.exe), ("roblox_pids", self.pids),
                            ("window_userid", 99), ("is_alive", True), ("internet_ok", True),
                            ("get_user", {"id": 42}), ("live_roblox_version", (self.build, "1")),
                            ("installer_running", False), ("kill", None), ("get_auth_ticket", "dummy"),
                            ("launch_roblox", (None, ""))]:
            self.enterContext(patch.object(app, name, return_value=value))
        self.enterContext(patch.object(app.psutil, "Process")).return_value.exe.return_value = str(self.exe)
        self.enterContext(patch.object(app, "_last_dispatch", 0))

    def test_launch_selected_blocked_before_any_side_effect(self):
        with self.assertRaises(app.UnsafeRejoin):
            app.quick_launch(self.acc, self.settings)
        app.kill.assert_not_called()
        app.get_auth_ticket.assert_not_called()
        app.launch_roblox.assert_not_called()

    def test_auto_rejoin_pauses_only_risky_account_until_manual_request(self):
        self.st.update(pid=6, force=True)
        self.engine.check(self.acc)
        self.assertTrue(self.st["paused_for_update"])
        self.assertFalse(self.engine.stop_evt.is_set())
        self.engine.check(self.acc)
        app.roblox_pids.assert_called_once()
        app.kill.assert_not_called()
        app.launch_roblox.assert_not_called()

    def test_compatible_history_allowed_and_unknown_blocked(self):
        self.path.write_text(self.path.read_text().replace(self.other, self.build))
        app.protect_other_games(42, self.settings, self.pids)
        with self.assertRaises(app.UnsafeRejoin):
            app.protect_other_games(77, self.settings, self.pids)
        app.protect_other_games(77, self.settings, set())

    def test_force_stops_queue_before_retry(self):
        self.path.write_text("Update mode is chosen as FORCE. Telemetry sent")
        with self.assertRaises(app.PlayerError):
            self.engine.check_launch_safety(self.pids, 0)
        self.assertTrue(self.engine.stop_evt.is_set())
        app.kill.assert_not_called()

    def test_all_previous_players_disappearing_stops_queue(self):
        app.is_alive.return_value = False
        with self.assertRaises(app.PlayerError):
            self.engine.check_launch_safety(self.pids, 0)
        self.assertTrue(self.engine.stop_evt.is_set())

    def test_delayed_shutdown_blocks_next_auto_rejoin(self):
        self.engine.last_protected_launch = (self.pids, time.time() - 10)
        app.is_alive.return_value = False
        with self.assertRaises(app.PlayerError):
            self.engine.check(self.acc, urgent=True)
        self.assertTrue(self.engine.stop_evt.is_set())
        app.get_auth_ticket.assert_not_called()
        app.launch_roblox.assert_not_called()

    def test_installer_collision_with_other_games_never_retries(self):
        self.path.write_text(self.path.read_text().replace(self.other, self.build))
        self.engine.pick_launched = Mock(return_value=None)
        self.st["update_failed"] = "busy"
        with self.assertRaises(app.UnsafeRejoin):
            self.engine.dispatch_game(self.acc, self.st, self.settings)
        app.launch_roblox.assert_called_once()
        app.kill.assert_not_called()

    def test_expired_cookie_is_not_reported_as_an_update_risk(self):
        self.st.update(uid=None, force=True)
        app.get_user.side_effect = app.CookieExpired("expired")
        self.engine.check(self.acc)
        self.assertFalse(self.st["paused_for_update"])
        self.assertGreater(self.st["next_try"], time.time())
        self.assertTrue(any("Cookie expired" in str(c) for c in self.ui.post.call_args_list))
        app.launch_roblox.assert_not_called()
