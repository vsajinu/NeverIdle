import threading
import unittest
from unittest.mock import Mock, patch

from desktop import rejoiner_gui as app


class InstanceTests(unittest.TestCase):
    def test_busy_then_released(self):
        with patch.object(app, "_mutex_handle", None), patch.object(app, "_mutex_owned", False), \
                patch.object(app.ctypes, "WinDLL", create=True) as dll, \
                patch.object(app.ctypes, "get_last_error", return_value=183, create=True), \
                patch.object(app.os, "name", "nt"):
            kernel = dll.return_value
            kernel.CreateMutexW.return_value = 10
            kernel.WaitForSingleObject.side_effect = [258, 0x80]
            self.assertFalse(app.grab_singleton_mutex())
            self.assertTrue(app.grab_singleton_mutex())
            self.assertTrue(app.grab_singleton_mutex())
            kernel.CreateMutexW.assert_called_once()
            self.assertEqual(kernel.WaitForSingleObject.call_count, 2)

    def test_blocked_start_and_selected_launch(self):
        ui = Mock(engine=None, oneshot=None, closing_players=False)
        ui.snapshot_accounts.return_value = [{"enabled": True}]
        ui.launch_ready.side_effect = lambda remote=False: app.App.launch_ready(ui, remote)
        with patch.object(app, "grab_singleton_mutex", return_value=False), \
                patch.object(app.messagebox, "showwarning"), patch.object(app, "Engine") as engine:
            app.App.start(ui)
            app.App.rejoin_ids(ui, ["a"])
            engine.assert_not_called()
            self.assertIsNone(ui.oneshot)

    def test_all_includes_tray_untracked_and_late_players_only(self):
        def process(pid, name):
            return Mock(pid=pid, info={"name": name})

        game = process(1, "RobloxPlayerBeta.exe")
        tray = process(2, "RobloxPlayerBeta.exe")
        late = process(3, "ROBLOXPLAYERBETA.EXE")
        studio = process(4, "RobloxStudioBeta.exe")
        unrelated = process(5, "Other.exe")
        scans = iter([[game, tray, studio, unrelated], [], [late]])
        with patch.object(app.psutil, "process_iter", side_effect=lambda _: next(scans, [])), \
                patch.object(app, "_remove_tray_icons"), patch.object(app, "mark_killed"), \
                patch.object(app.time, "monotonic", side_effect=[10 + n * 0.1 for n in range(100)]), \
                patch.object(app.time, "sleep"), patch.object(app, "_last_dispatch", 10):
            self.assertEqual(app.close_players(), (3, 0))
        for p in (game, tray, late):
            p.kill.assert_called_once()
            p.cmdline.assert_not_called()
        studio.kill.assert_not_called()
        unrelated.kill.assert_not_called()

    def test_denied_player_reported_as_remaining(self):
        player = Mock(pid=123)
        player.kill.side_effect = app.psutil.AccessDenied(123)
        with patch.object(app, "all_players", return_value=[player]), \
                patch.object(app, "_remove_tray_icons"), patch.object(app, "mark_killed") as mark, \
                patch.object(app.time, "monotonic", side_effect=[1, 1, 1, 8]), patch.object(app.time, "sleep"):
            self.assertEqual(app.close_players(), (0, 1))
            mark.assert_not_called()

    def test_cancellation_prevents_late_launch(self):
        stop = threading.Event()
        stop.set()
        with patch.object(app.os, "startfile", create=True) as launch:
            app.launch_roblox("test", app.DEFAULT_SETTINGS, stop)
            launch.assert_not_called()

    def test_kill_all_cancels_work_even_without_visible_windows(self):
        ui = Mock(closing_players=False, auto_start_timer="pending")
        with patch.object(app.threading, "Thread") as worker:
            app.App.close_all_now(ui)
            ui.stop.assert_called_once()
            ui.oneshot_stop.set.assert_called_once()
            ui.after_cancel.assert_called_once_with("pending")
            worker.return_value.start.assert_called_once()
            self.assertFalse(app.App.launch_ready(ui))
