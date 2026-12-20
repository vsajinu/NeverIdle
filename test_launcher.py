import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import rejoiner_gui as app


class LauncherTests(unittest.TestCase):
    def test_failed_build_is_skipped_and_complete_build_is_reused(self):
        with tempfile.TemporaryDirectory() as root, patch.object(app, "DATA_DIR", Path(root)):
            def build(cmd, **kwargs):
                folder = Path(root) / "builds" / cmd[cmd.index("-BuildId") + 1]
                exe = folder / "dist" / "NeverIdle" / "NeverIdle.exe"
                exe.parent.mkdir(parents=True)
                exe.touch()
                if run.call_count == 1:
                    raise subprocess.CalledProcessError(1, cmd)

            with patch.object(app.subprocess, "run", side_effect=build) as run:
                self.assertFalse(app.launch_local_app())
                exe = app.local_executable()
                self.assertTrue(exe.exists())
                self.assertEqual(app.local_executable(), exe)
                self.assertEqual(run.call_count, 2)
                self.assertEqual(len(list(Path(root).glob("builds/*/ready"))), 1)

    def test_launch_error_falls_back_to_source(self):
        with patch.object(app, "local_executable", side_effect=PermissionError()):
            self.assertFalse(app.launch_local_app())
