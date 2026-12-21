import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, call, patch

from desktop import rejoiner_gui as app


class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        get = patch.object(app.requests, "get")
        self.response = get.start().return_value.__enter__.return_value
        self.addCleanup(get.stop)
        self.name = "NeverIdle-Setup-99.0.0"
        self.asset = {"browser_download_url":
                      f"https://github.com/{app.GITHUB_REPO}/releases/download/v99.0.0/{self.name}.zip"}
        self.prepare(self.name + ".exe")

    def prepare(self, filename):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr(filename, b"test setup")
        raw = data.getvalue()
        self.asset.update(size=len(raw), digest="sha256:" + hashlib.sha256(raw).hexdigest())
        self.response.iter_content.return_value = [raw[:10], raw[10:]]

    def download(self):
        self.progress = Mock()
        return app.download_update("99.0.0", {"assets": [self.asset]}, self.folder, self.progress)

    def test_verified_setup(self):
        self.assertEqual(self.download().read_bytes(), b"test setup")
        self.progress.assert_called_with(100)

    def test_invalid_checksum(self):
        self.asset["digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValueError):
            self.download()
        self.assertFalse(list(self.folder.iterdir()))

    def test_wrong_filename(self):
        self.prepare("other.exe")
        with self.assertRaises(ValueError):
            self.download()
        self.assertFalse(list(self.folder.iterdir()))

    def test_unexpected_url(self):
        self.asset["browser_download_url"] = "https://example.org/setup.zip"
        with self.assertRaises(ValueError):
            self.download()
        self.response.iter_content.assert_not_called()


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
        self.assertEqual(ui.post.call_args_list, [call("roblox_version", "1", "old"), call("roblox_version", "2", "new")])
        self.assertEqual(ui.watcher.stop_evt.wait.call_args_list, [call(5)] * 4)
