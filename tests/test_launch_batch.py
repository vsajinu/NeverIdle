import threading
import unittest
from unittest.mock import Mock, patch

from desktop import rejoiner_gui as app


class LaunchBatchTests(unittest.TestCase):
    def launch(self, results):
        """Launch Selected with accounts a, b, c; returns (accounts tried, events posted)."""
        ui = Mock(engine=None, oneshot=None, lock=threading.Lock())
        ui.find.side_effect = lambda i: {"id": i, "name": i}
        ui.get_settings.return_value = {"seconds_between_launches": 0}
        with patch.object(app, "quick_launch", side_effect=results) as launch:
            app.App.rejoin_ids(ui, ["a", "b", "c"])
            ui.oneshot.join(5)
        return [c.args[0]["id"] for c in launch.call_args_list], [c.args for c in ui.post.call_args_list]

    def test_risky_account_is_skipped_and_reported_once(self):
        tried, events = self.launch([app.UnsafeRejoin("first"), "", app.CheckFailed("third")])
        self.assertEqual(tried, ["a", "b", "c"])
        self.assertEqual(events[-1], ("launch_skipped", [("a", "first"), ("c", "third")]))
        self.assertNotIn("player_error", [e[0] for e in events])

    def test_problems_that_affect_every_account_stop_the_batch(self):
        for error in (app.InstallerConflict("busy"), app.PlayerError("forced update")):
            tried, events = self.launch([error])
            self.assertEqual(tried, ["a"])
            self.assertEqual(events[-1], ("player_error", str(error)))
