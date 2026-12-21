import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from desktop import rejoiner_gui as app


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app, "ACTIVITY_DIR", self.folder))

    def read(self, name):
        return [json.loads(line)["m"] for line in (self.folder / name).read_text().splitlines()]

    def test_last_session_is_kept(self):
        (self.folder / "2026-01-01.jsonl").write_text("{}")
        for text in ("one", "two", "three"):
            app.ActivityLog().add("info", None, text)
        self.assertEqual((self.read("session.jsonl"), self.read("previous.jsonl")), (["three"], ["two"]))
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_size_is_limited(self):
        log = app.ActivityLog()
        with patch.object(log, "MAX_BYTES", 10):
            for i in range(20):
                log.add("info", None, str(i))
        self.assertEqual((self.read("session.jsonl"), self.read("previous.jsonl")), (["19"], ["18"]))

    def test_only_problems_reach_the_footer(self):
        ui = Mock(last_problem=None)
        ui.shown_name.return_value = "Account 1"
        ui.show_problem.side_effect = lambda: app.App.show_problem(ui)
        app.App.write_log(ui, "Launched.", "Example")
        ui.notice.configure.assert_not_called()
        app.App.write_log(ui, "Couldn't launch:\nbusy", "Example")
        self.assertIn("Account 1: Couldn't launch: busy", ui.notice.configure.call_args.kwargs["text"])
        app.App.dismiss_problem(ui)
        self.assertEqual(ui.notice.configure.call_args.kwargs["text"], "")
