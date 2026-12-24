import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from desktop import rejoiner_gui as app


class PositioningTests(unittest.TestCase):
    def test_relaunch(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(
                app, "CONFIG_PATH", Path(folder) / "config.json"):
            cfg = app.load_config()
            cfg["accounts"] = [dict(id=k, name=k, cookie="dummy") for k in "abc"]
            closed = [2, 10, 20, 510, 420, 0]
            cfg["accounts"][2]["position"] = closed
            ui = SimpleNamespace(cfg=cfg, lock=threading.Lock(), win_pid={}, write_log=Mock())
            ui.snapshot_accounts = lambda: ui.cfg["accounts"]
            ui.shown_pid = {"a": 1, "b": 2}.get
            front = [0, -800, 50, -100, 650, 0]
            back = [1, 100, 100, 900, 700, 1]
            with patch.object(app, "game_windows", return_value=[(11, 1), (22, 2), (33, 3)]), \
                    patch.object(app, "capture_position", side_effect=[front, back]):
                app.App.position_windows(ui, save=True)

            ui.cfg = app.load_config()
            self.assertEqual(ui.cfg["accounts"][2]["position"], closed)
            ui.win_pid = {"a": 5, "b": 4}
            with patch.object(app, "game_windows", return_value=[(44, 4), (55, 5)]), \
                    patch.object(app, "deploy_position", return_value=True) as deploy:
                app.App.position_windows(ui, save=False)
                self.assertEqual(deploy.call_args_list, [call(44, back), call(55, front)])

    def test_launch_modes(self):
        pos = [0, 10, 20, 510, 420, 0]
        log = Mock()
        log.read_text.return_value = "userid:42 setStage: (stage:UGCGame)"
        with patch.object(app.threading, "Thread") as thread, \
                patch.object(app.time, "sleep"), patch.object(app, "ctypes") as native, \
                patch.object(app, "game_windows", return_value=[(11, 1)]), \
                patch.object(app, "find_log_for_pid", return_value=log), \
                patch.object(app, "log_userid", return_value=42), \
                patch.object(app, "make_fullscreen") as maximize, \
                patch.object(app, "deploy_position") as deploy:
            native.windll.user32.IsWindow.return_value = False
            app.position_when_ready(42, {})
            thread.assert_not_called()
            for mode in (True, False):
                app.position_when_ready(42, {"fullscreen": mode, "position": pos})
                thread.call_args.kwargs["target"]()
            maximize.assert_called_once_with(11)
            deploy.assert_called_once_with(11, pos)
