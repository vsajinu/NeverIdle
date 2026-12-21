import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop import rejoiner_gui as app


class OldBuildTests(unittest.TestCase):
    def test_keeps_the_newest_and_whatever_is_running(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root, \
                patch.object(app, "DATA_DIR", Path(root)):
            cache = Path(root, "builds")

            def build(char, age, ready=True):
                folder = cache / (char * 32)
                exe = folder / app.BUILT_EXE
                exe.parent.mkdir(parents=True)
                shutil.copy(Path(os.environ["SystemRoot"], "System32", "ping.exe"), exe)
                if ready:
                    (folder / "ready").touch()
                    os.utime(folder / "ready", (time.time() - age,) * 2)
                os.utime(folder, (time.time() - age,) * 2)
                return folder

            for i, char in enumerate("abcd"):
                build(char, i * 60)
            build("e", 60, ready=False)      # being built right now
            build("f", 200000, ready=False)  # failed long ago
            (cache / "mine").mkdir()
            exe = cache / ("d" * 32) / app.BUILT_EXE
            running = subprocess.Popen([str(exe), "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL)
            try:
                app.remove_old_builds()
                self.assertEqual({f.name[:4] for f in cache.iterdir()}, {"aaaa", "bbbb", "dddd", "eeee", "mine"})
                self.assertTrue((exe.parents[2] / "ready").exists())  # nothing in it was touched
            finally:
                running.kill()
                running.wait()
            app.remove_old_builds()
            self.assertEqual({f.name[:4] for f in cache.iterdir()}, {"aaaa", "bbbb", "eeee", "mine"})
