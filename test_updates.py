import unittest
from unittest.mock import Mock, call, patch

import rejoiner_gui as app


class UpdateTests(unittest.TestCase):
    def test_update_after_five_seconds(self):
        ui = Mock()
        ui.cfg = {"discord": {"webhook": "test", "events": {"roblox_update": True}}}
        ui.watcher.stop_evt.is_set.side_effect = [False, False, False, False, True]
        cache = {"at": 0, "val": ("old", "1"), "retry": 0}
        with patch.object(app, "_live_version", cache), patch.object(app.requests, "get") as get, \
                patch.object(app.time, "monotonic", side_effect=[0]*3 + [5]*3 + [10]*3 + [15]*3):
            get.return_value.json.side_effect = [
                {"clientVersionUpload": "new", "version": "2"}, ValueError()]
            app.App.watch_roblox_updates(ui)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(ui.post.call_args_list, [call("roblox_version", "1"), call("roblox_version", "2")])
        self.assertEqual(ui.watcher.stop_evt.wait.call_args_list, [call(5)] * 4)
