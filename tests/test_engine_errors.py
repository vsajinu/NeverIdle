import unittest
from unittest.mock import Mock, patch

from desktop import rejoiner_gui as app


class EngineErrorTests(unittest.TestCase):
    def setUp(self):
        self.ui = Mock()
        self.ui.get_settings.return_value = dict(app.DEFAULT_SETTINGS)
        self.accounts = [dict(id=i, name=i, enabled=True, cookie=i, place_id=1) for i in ("a", "b")]
        self.ui.snapshot_accounts.return_value = self.accounts
        self.engine = app.Engine(self.ui)

    def posts(self, kind):
        return [c.args for c in self.ui.post.call_args_list if c.args[0] == kind]

    def test_one_broken_account_does_not_stop_the_others(self):
        checked = []

        def check(acc, urgent):
            checked.append(acc["id"])
            if acc["id"] == "a":
                raise OSError("transient")

        self.engine.close_dead_windows = Mock()
        self.engine.wait_for_changes = lambda _: len(checked) >= 4 and self.engine.stop_evt.set()
        with patch.object(app, "custom_player"), patch.object(self.engine, "adopt_existing"), \
                patch.object(self.engine, "check_account", side_effect=check):
            self.engine.run()
        self.assertEqual(checked, ["a", "b", "a", "b"])
        self.assertGreater(self.engine.st("a")["next_try"], 0)
        self.assertEqual(len(self.posts("alert")), 1)
        self.assertFalse(self.posts("player_error"))

    def test_nothing_ends_auto_rejoin_by_itself(self):
        rounds = []

        def check_all():
            rounds.append(1)
            if len(rounds) == 3:
                self.engine.stop_evt.set()  # the user pressed Stop
            raise OSError("x")

        self.engine.wait = Mock()
        with patch.object(app, "custom_player", side_effect=app.PlayerError("missing")), \
                patch.object(self.engine, "adopt_existing"), patch.object(self.engine, "check_all", check_all):
            self.engine.run()
        self.assertEqual(len(rounds), 3)
        self.assertEqual(len(self.posts("player_error")), 1)
