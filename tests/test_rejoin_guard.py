import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from desktop import rejoiner_gui as app


class RejoinGuardTests(unittest.TestCase):
    real_get_user = staticmethod(app.get_user)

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

    def test_launch_anyway_skips_the_build_check_but_still_stops_on_a_forced_update(self):
        self.engine.launch_anyway = True
        self.engine.pick_launched = Mock(return_value=6)
        self.enterContext(patch.object(app, "position_when_ready"))
        app.quick_launch(self.acc, self.settings, worker=self.engine)
        app.launch_roblox.assert_called_once()
        self.engine.last_protected_launch = None
        app.launch_roblox.side_effect = lambda *a: (
            time.sleep(0.05),  # Windows stamps new files up to 16 ms early
            self.path.with_name("2_20261221T175937Z_Player_FGHIJ_last.log").write_text(
                "Update mode is chosen as FORCE"), (None, ""))[-1]
        with self.assertRaises(app.PlayerError) as caught:
            app.quick_launch(self.acc, self.settings, worker=self.engine)
        self.assertNotIsInstance(caught.exception, app.UnsafeRejoin)
        self.assertTrue(self.engine.stop_evt.is_set())

    def test_risky_account_waits_and_launches_once_it_is_safe(self):
        app.is_alive.side_effect = bool  # no window yet
        self.st["pid"] = None
        for _ in range(2):  # still risky: checked again, reported once
            self.st["next_try"] = 0
            self.engine.check(self.acc)
            self.assertGreater(self.st["next_try"], time.time())
        self.assertEqual(len([c for c in self.ui.post.call_args_list if c.args[0] == "client_change"]), 1)
        self.assertFalse(self.engine.stop_evt.is_set())
        app.kill.assert_not_called()
        app.launch_roblox.assert_not_called()
        app.roblox_pids.return_value = set()  # the other games closed: nothing left to protect
        self.engine.dispatch_game = Mock(return_value=(None, ""))
        self.st["next_try"] = 0
        self.engine.check(self.acc)
        self.engine.dispatch_game.assert_called_once()

    def test_auto_rejoin_stays_on_when_all_other_players_close(self):
        self.engine.auto = True
        app.is_alive.return_value = False
        self.engine.check_account = Mock()
        for n, delay in enumerate((0, 60, 120), 1):
            launch = (self.pids, time.time() - n)
            self.engine.last_protected_launch = launch
            self.engine.hold_until = 0
            self.engine.check(self.acc)
            self.engine.check_launch_safety(*launch)  # the same launch isn't counted twice
            self.assertAlmostEqual(self.engine.hold_until, time.time() + delay, delta=2)
            self.assertEqual(self.engine.check_account.call_count, 1)  # only the first goes straight on
        self.assertFalse(self.engine.stop_evt.is_set())
        self.assertEqual(self.engine.losses, 3)
        self.st["force"] = True  # Rejoin was clicked: no waiting
        self.engine.check(self.acc)
        self.assertEqual(self.engine.check_account.call_count, 2)

    def test_auto_rejoin_stays_on_after_a_forced_update(self):
        self.engine.auto = True
        self.path.write_text("Update mode is chosen as FORCE. Telemetry sent")
        self.engine.check_launch_safety(self.pids, 0.5)
        self.assertFalse(self.engine.stop_evt.is_set())
        self.assertAlmostEqual(self.engine.hold_until, time.time() + 60, delta=2)

    def test_other_player_errors_are_retried(self):
        self.engine.check_account = Mock(side_effect=[app.PlayerError("missing"), app.InstallerConflict("busy")])
        for _ in range(2):
            self.st["next_try"] = 0
            self.engine.check(self.acc)
            self.assertGreater(self.st["next_try"], time.time())
        self.assertFalse(self.engine.stop_evt.is_set())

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

    def test_delayed_shutdown_stops_the_rest_of_a_batch(self):
        self.engine.last_protected_launch = (self.pids, time.time() - 10)
        app.is_alive.return_value = False
        with self.assertRaises(app.PlayerError):
            app.quick_launch(self.acc, self.settings, worker=self.engine)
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
        self.assertFalse(self.st.get("update_risk"))
        self.assertGreater(self.st["next_try"], time.time())
        self.assertTrue(any("Cookie expired" in str(c) for c in self.ui.post.call_args_list))
        app.launch_roblox.assert_not_called()

    def test_temporary_lookup_failure_is_checked_again(self):
        self.path.write_text(self.path.read_text().replace(self.other, self.build))
        self.settings["roblox_version"] = "newest"
        self.enterContext(patch.object(app, "window_hung", return_value=False))
        log = self.path.with_name("window.log")
        log.write_text("Disconnected")
        self.st.update(pid=6, log_path=log)
        self.engine.launch = Mock()
        app.live_roblox_version.return_value = None
        with patch.object(app, "custom_player", return_value=None), \
                patch.object(app, "log_marks", side_effect=lambda text, _: (-1, 5 if text else -1, -1, "x")):
            self.engine.check(self.acc)
            self.assertFalse(self.st.get("update_risk"))
            app.kill.assert_not_called()
            self.engine.check(self.acc)  # still waiting
            app.live_roblox_version.assert_called_once()
            self.st["next_try"] = 0
            self.engine.check(self.acc)
            alerts = [c for c in self.ui.post.call_args_list if c.args[:2] == ("alert", "failed")]
            self.assertEqual(len(alerts), 1)  # not one a minute
            self.st["next_try"] = 0
            app.live_roblox_version.return_value = (self.build, "1")
            self.engine.wait = Mock(return_value=False)
            self.engine.check(self.acc)
        app.kill.assert_called_once_with(6)
        self.engine.launch.assert_called_once()

    def test_window_that_recovers_by_itself_is_left_alone(self):
        self.enterContext(patch.object(app, "window_hung", return_value=False))
        log = self.path.with_name("window.log")
        log.write_text("back")
        self.st.update(pid=6, log_path=log, launched_at=time.time(), recheck="Disconnected (x)")
        self.engine.restart = Mock()
        with patch.object(app, "log_marks", return_value=(3, -1, -1, "")):
            self.engine.check(self.acc)
        self.engine.restart.assert_not_called()
        self.assertIsNone(self.st["recheck"])

    def test_which_failures_are_temporary(self):
        with self.assertRaises(app.CheckFailed):
            app.protect_other_games(None, self.settings, self.pids)
        with patch.object(app, "last_userid", side_effect=PermissionError), self.assertRaises(app.CheckFailed):
            app.protect_other_games(42, self.settings, self.pids)
        for uid in (42, 77):  # another build, and no history: only the user can decide
            with self.assertRaises(app.UnsafeRejoin) as caught:
                app.protect_other_games(uid, self.settings, self.pids)
            self.assertNotIsInstance(caught.exception, app.CheckFailed)

    def test_refused_login_is_told_apart_from_a_network_error(self):
        with patch.object(app.requests.Session, "get") as get:
            get.return_value.status_code = 401
            with patch.object(app, "get_user", self.real_get_user):
                self.engine.account_uid(self.acc, self.engine.st("b"))
                get.side_effect = OSError
                self.engine.account_uid(self.acc, self.engine.st("c"))
        self.assertEqual((self.engine.st("b")["expired"], self.engine.st("c")["expired"]), (True, False))
