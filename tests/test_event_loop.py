import queue
import unittest
from unittest.mock import MagicMock, patch

from desktop import rejoiner_gui as app


class EventLoopTests(unittest.TestCase):
    def setUp(self):
        ui = self.ui = MagicMock(engine=None, events=queue.Queue())
        ui.handle_event.side_effect = lambda ev: app.App.handle_event(ui, ev)
        ui.event_failed.side_effect = lambda ev, exc: app.App.event_failed(ui, ev, exc)

    def test_failed_event_does_not_stop_the_loop(self):
        self.ui.persist.side_effect = PermissionError("config.json is locked")
        self.ui.cfg = {"game_names": {}}
        self.ui.events.put(("game_name", "1", "Game"))
        self.ui.events.put(("log", "after", None))
        app.App.drain(self.ui)
        self.assertTrue(self.ui.events.empty())
        self.assertIn("PermissionError", self.ui.write_log.call_args_list[0].args[0])
        self.assertEqual(self.ui.write_log.call_args.args, ("after", None, None))
        self.ui.after.assert_called_once_with(50, self.ui.drain)

    def test_dialogs_run_outside_the_loop(self):
        self.ui.events.put(("web_cmd", "remove", ["a"], "Phone", {}, "device"))
        self.ui.events.put(("players_closed", 0, None))
        self.ui.events.put(("log", "stop", None))
        app.App.drain(self.ui)
        self.ui.web_command.assert_not_called()
        self.ui.players_closed.assert_not_called()
        self.ui.write_log.assert_called_once_with("stop", None, None)
        for scheduled in [c.args[1] for c in self.ui.after.call_args_list if c.args[0] == 0]:
            scheduled()
        self.ui.web_command.assert_called_once_with("remove", ["a"], "Phone", {}, "device")
        self.ui.players_closed.assert_called_once_with(0, None)

    def test_remote_launch_never_opens_a_dialog(self):
        self.ui.closing_players = False
        with patch.object(app, "grab_singleton_mutex", return_value=False), \
                patch.object(app.messagebox, "showwarning") as dialog:
            self.assertFalse(app.App.launch_ready(self.ui, remote=True))
            dialog.assert_not_called()
            self.assertFalse(app.App.launch_ready(self.ui))
            dialog.assert_called_once()
