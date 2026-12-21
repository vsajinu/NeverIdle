import queue
import unittest
from unittest.mock import MagicMock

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
