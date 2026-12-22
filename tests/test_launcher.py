import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop import rejoiner_gui as app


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
                run.assert_not_called()
                app.prepare_local_app()
                self.assertIsNone(app.local_executable(build_if_missing=False))
                exe = app.local_executable()
                self.assertTrue(exe.exists())
                self.assertEqual(app.local_executable(), exe)
                self.assertEqual(run.call_count, 2)
                self.assertEqual(len(list(Path(root).glob("builds/*/ready"))), 1)
                with patch.object(app.subprocess, "Popen") as launch, \
                        patch.object(app.sys, "argv", ["app", "--ensure-packages", "--minimized"]):
                    self.assertTrue(app.launch_local_app())
                    launch.assert_called_once()
                    self.assertEqual(launch.call_args.args, ([str(exe), "--minimized"],))
                    env = launch.call_args.kwargs["env"]
                with patch.object(app, "FROZEN", True), patch.dict(app.os.environ, env):
                    with patch.object(app.sys, "executable", str(exe)):  # never point at a cached build
                        self.assertIn(str(Path(app.__file__).resolve()), app.launch_command())
                        self.assertNotIn("builds", app.launch_command())
                    with patch.object(app.sys, "executable", "C:/Apps/NeverIdle.exe"):  # installed
                        self.assertEqual(app.launch_command(True), '"C:/Apps/NeverIdle.exe" --minimized')

    def test_pip_only_runs_for_missing_or_changed_pins(self):
        with tempfile.TemporaryDirectory() as root, patch.object(app, "HERE", Path(root)), \
                patch("importlib.metadata.version", return_value="1.2.3"), \
                patch.object(app.subprocess, "run") as run:
            requirements = Path(root) / "requirements.txt"
            requirements.write_text("example==1.2.3\n")
            app.ensure_packages()
            run.assert_not_called()
            requirements.write_text("example==1.2.4\n")
            app.ensure_packages()
            run.assert_called_once()

    def test_launch_error_falls_back_to_source(self):
        with patch.object(app, "local_executable", side_effect=PermissionError()):
            self.assertFalse(app.launch_local_app())
