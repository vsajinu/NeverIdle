import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from desktop import rejoiner_gui as app


class InstallerWaitTests(unittest.TestCase):
    def setUp(self):
        self.engine = app.Engine(Mock())
        self.acc = dict(id="a", name="Example", cookie="dummy", place_id=42)
        self.st = self.engine.st("a")
        self.st["uid"] = 42
        self.settings = dict(app.DEFAULT_SETTINGS, roblox_version="current")
        self.now = 100
        self.engine.wait = lambda delay: setattr(self, "now", self.now + delay)
        self.engine.find_account_window = Mock(return_value=None)
        self.enterContext(patch.object(app.time, "monotonic", lambda: self.now))
        self.enterContext(patch.object(app, "_last_dispatch", 0))
        self.busy = self.enterContext(patch.object(app, "installer_running", return_value=False))
        self.ticket = self.enterContext(patch.object(app, "get_auth_ticket", side_effect=["first", "second"]))
        self.launch = self.enterContext(patch.object(app, "launch_roblox", return_value=(None, "")))
        self.enterContext(patch.object(app, "roblox_pids", return_value=set()))
        self.kill = self.enterContext(patch.object(app, "kill"))
        self.engine.pick_launched = Mock(return_value=123)

    def dispatch(self):
        return self.engine.dispatch_game(self.acc, self.st, self.settings)

    def test_delayed_updater_and_process_handoff(self):
        app._last_dispatch = 95
        self.busy.side_effect = lambda: 101 <= self.now < 105 or 106 <= self.now < 110
        self.dispatch()
        self.assertEqual(self.now, 112)
        self.ticket.assert_called_once()
        self.launch.assert_called_once()

    def test_stop_during_wait(self):
        self.busy.return_value = True
        self.engine.wait = lambda delay: self.engine.stop_evt.set()
        self.dispatch()
        self.ticket.assert_not_called()
        self.launch.assert_not_called()

    def test_stuck_installer_times_out(self):
        self.busy.return_value = True
        with self.assertRaises(TimeoutError):
            self.dispatch()
        self.launch.assert_not_called()

    def test_installer_starts_during_ticket_request(self):
        self.busy.side_effect = [False, True, True, False, False, False, False, False, False]
        self.dispatch()
        self.launch.assert_called_once()
        self.assertIn("second", self.launch.call_args.args[0])

    def test_conflict_retries_once_with_fresh_ticket(self):
        self.st["update_failed"] = "busy"
        self.engine.pick_launched.side_effect = [None, 123]
        self.dispatch()
        self.assertEqual(self.st["pid"], 123)
        self.assertEqual(self.launch.call_count, 2)
        self.assertIn("first", self.launch.call_args_list[0].args[0])
        self.assertIn("second", self.launch.call_args_list[1].args[0])
        self.kill.assert_not_called()

    def test_already_opened_during_retry(self):
        self.st["update_failed"] = "busy"
        self.engine.pick_launched.return_value = None
        self.engine.find_account_window.return_value = 456
        self.dispatch()
        self.assertEqual(self.st["pid"], 456)
        self.launch.assert_called_once()
        self.kill.assert_not_called()

    def test_second_collision_stops_immediate_retries(self):
        self.st["update_failed"] = "busy"
        self.engine.pick_launched.return_value = None
        self.dispatch()
        self.assertEqual(self.launch.call_count, 2)
        self.assertIsNone(self.st["pid"])

    def test_unrelated_failure_has_no_immediate_retry(self):
        self.st["update_failed"] = "failed"
        self.engine.pick_launched.return_value = None
        self.dispatch()
        self.launch.assert_called_once()

    def test_log_failure_types_and_stale_log(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "LOG_DIR", Path(folder)):
            log = Path(folder) / "RobloxPlayerInstaller_example.log"
            log.write_text("Reporting Installer Failure")
            self.assertEqual(app.installer_failure(time.time()-10), "failed")
            log.write_text("Cannot continue installation because another RobloxPlayerInstaller is running.")
            self.assertEqual(app.installer_failure(time.time()-10), "busy")
            self.assertIsNone(app.installer_failure(time.time()+1))

    def test_launch_selected_recovers_without_touching_other_windows(self):
        ui = Mock()
        other = dict(pid=20, game=True, tray=False)
        joined = dict(pid=21, game=True, tray=False)
        with patch.object(app, "custom_player"), patch.object(app, "get_user", return_value={"id": 42}), \
                patch.object(app, "is_alive", return_value=True), patch.object(app, "position_when_ready"), \
                patch.object(app, "window_userid", side_effect=lambda pid: 42 if pid == 21 else 99), \
                patch.object(app, "installer_failure", return_value="busy"), \
                patch.object(app, "_roblox_procs", side_effect=[[other], [other], [other, joined]]), \
                patch.object(app.Engine, "wait", side_effect=self.engine.wait):
            app.quick_launch(self.acc, self.settings, app=ui)
        self.assertEqual(self.launch.call_count, 2)
        self.kill.assert_not_called()
