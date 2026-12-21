import unittest
from unittest.mock import patch

from desktop import rejoiner_gui as app


class KillTests(unittest.TestCase):
    def test_only_roblox_players_are_closed(self):
        with patch.object(app.psutil, "Process") as process, patch.object(app, "mark_killed") as marked:
            process.return_value.name.return_value = "notepad.exe"
            process.return_value.cmdline.return_value = ["notepad.exe"]
            app.kill(5)
            process.return_value.kill.assert_not_called()
            marked.assert_not_called()
            process.return_value.name.return_value = "RobloxPlayerBeta.exe"
            app.kill(5)
            process.return_value.kill.assert_called_once()
            marked.assert_called_once_with(5)
