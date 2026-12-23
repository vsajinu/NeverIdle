import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from desktop import rejoiner_gui as app


class PlayerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.player = root / "My Player.exe"
        self.player.touch()
        self.dll = root / "RobloxPlayerBeta.dll"
        self.dll.touch()
        (root / "content").mkdir()
        self.settings = dict(app.DEFAULT_SETTINGS, roblox_version="custom", roblox_player_path=str(self.player))
        self.acc = dict(id="a", name="Example", place_id=42, cookie="dummy", enabled=True)
        for name, value in [("_verified_players", {}), ("_player_names", set()),
                            ("verify_player_signature", Mock())]:
            item = patch.object(app, name, value)
            item.start()
            self.addCleanup(item.stop)

    def test_previous_migrates_to_latest(self):
        settings = app.fix_settings(dict(self.settings, roblox_version="previous"))
        with patch.object(app.os, "startfile", create=True) as latest:
            app.launch_roblox("test", settings)
            latest.assert_called_once_with("test")
            app.verify_player_signature.assert_not_called()

    def test_current_pins_once_and_preserves_custom(self):
        root = self.player.parent
        build = "version-0123456789abcdef"
        folder = root / build
        folder.mkdir()
        exe = folder / "RobloxPlayerBeta.exe"
        exe.touch()
        (folder / self.dll.name).touch()
        (folder / "content").mkdir()
        with patch.object(app, "ROBLOX_VERSIONS_DIR", root), \
                patch.object(app, "reset_roblox_channel", side_effect=["ztest", ""]) as reset, \
                patch.object(app, "fetch_production_version", return_value=(build, "1")) as fetch, \
                patch.object(app.subprocess, "Popen") as spawn, \
                patch.object(app.os, "startfile", create=True) as latest:
            settings = app.fix_settings(dict(self.settings, roblox_version="current",
                                             roblox_current_build=app.pin_current_player()))
            fetch.return_value = ("version-1111111111111111", "2")
            for uri, switched in (("launch", True), ("rejoin", False)):
                spawn.side_effect = lambda *a, n=reset.call_count, **k: self.assertEqual(reset.call_count, n + 1)
                player, note = app.launch_roblox(uri, settings)
                self.assertEqual((player, "ztest test version" in note), (exe, switched))
                self.assertEqual(spawn.call_args.args[0], [str(exe), uri])
            fetch.assert_called_once()
            app.verify_player_signature.assert_called_once_with(exe)
            exe.unlink()
            with self.assertRaises(app.PlayerError):
                app.launch_roblox("missing", settings)
            self.assertEqual(spawn.call_count, 2)
            latest.assert_not_called()
            self.assertEqual(app.custom_player(dict(settings, roblox_version="custom")), self.player)

    def test_channel_reset(self):
        import winreg
        key = r"Software\NeverIdleTest"
        with patch.object(app, "CHANNEL_KEY", key):
            self.assertEqual(app.reset_roblox_channel(), "")  # no key: nothing to do, none created
            with self.assertRaises(FileNotFoundError):
                winreg.OpenKey(winreg.HKEY_CURRENT_USER, key)
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
                self.addCleanup(winreg.DeleteKey, winreg.HKEY_CURRENT_USER, key)
                self.assertEqual(app.reset_roblox_channel(), "")
                for before, returned, after in (("ztest", "ztest", ""), ("", "", ""), ("production", "", "production")):
                    winreg.SetValueEx(k, "www.roblox.com", 0, winreg.REG_SZ, before)
                    self.assertEqual(app.reset_roblox_channel(), returned)
                    self.assertEqual(winreg.QueryValueEx(k, "www.roblox.com"), (after, winreg.REG_SZ))
            with patch.object(winreg, "OpenKey", side_effect=PermissionError), self.assertRaises(app.CheckFailed):
                app.reset_roblox_channel()

    def test_only_current_resets_the_channel(self):
        with patch.object(app, "reset_roblox_channel") as reset, patch.object(app.subprocess, "Popen"), \
                patch.object(app.os, "startfile", create=True):
            app.launch_roblox("test", self.settings)
            app.launch_roblox("test", dict(self.settings, roblox_version="newest"))
            reset.assert_not_called()

    def test_current_rejects_invalid_or_unavailable_production(self):
        with patch.object(app, "fetch_production_version", return_value=("../invalid", "1")) as fetch:
            with self.assertRaises(app.PlayerError):
                app.pin_current_player()
            fetch.side_effect = app.requests.Timeout()
            with self.assertRaises(app.PlayerError):
                app.pin_current_player()

    def test_clients_share_choice_and_recheck_changes(self):
        with patch.object(app.subprocess, "Popen") as spawn:
            for i in range(6):
                app.launch_roblox(str(i), self.settings)
            self.assertEqual([c.args[0] for c in spawn.call_args_list],
                             [[str(self.player), str(i)] for i in range(6)])
            self.assertEqual(spawn.call_args.kwargs["cwd"], str(self.player.parent))
            app.verify_player_signature.assert_called_once_with(self.player)
            self.dll.write_bytes(b"changed")
            app.verify_player_signature.side_effect = app.PlayerError("unsigned")
            with self.assertRaises(app.PlayerError):
                app.launch_roblox("test", self.settings)
            self.assertEqual(spawn.call_count, 6)

    def test_missing_client_preserves_running_windows(self):
        self.player.unlink()
        ui = Mock()
        ui.get_settings.return_value = self.settings
        with patch.object(app, "kill") as kill, patch.object(app, "get_auth_ticket") as ticket, \
                patch.object(app.os, "startfile", create=True) as latest:
            with self.assertRaises(app.PlayerError):
                app.quick_launch(self.acc, self.settings)
            with self.assertRaises(app.PlayerError):
                app.Engine(ui).restart(self.acc, {"pid": 123}, "Rejoin requested")
            kill.assert_not_called()
            ticket.assert_not_called()
            latest.assert_not_called()

    def test_launch_selected_start_and_rejoin_use_same_player(self):
        ui = Mock()
        ui.get_settings.return_value = self.settings
        engine = app.Engine(ui)
        state = engine.st("a")
        engine.pick_launched = Mock(return_value=None)
        engine.retry_later = Mock()
        with patch.object(app, "get_user", return_value={"id": 1}), \
                patch.object(app.Engine, "pick_launched", return_value=100), \
                patch.object(app, "installer_running", return_value=False), \
                patch.object(app, "get_auth_ticket", return_value="dummy"), \
                patch.object(app, "build_launch_uri", return_value="test-uri"), \
                patch.object(app, "roblox_pids", return_value=set()), \
                patch.object(app, "internet_ok", return_value=True), \
                patch.object(app, "position_when_ready"), patch.object(app, "stale_tray_record", return_value=False), \
                patch.object(app.subprocess, "Popen") as spawn:
            app.quick_launch(self.acc, self.settings)
            engine.launch(self.acc, state)
            engine.restart(self.acc, state, "Rejoin requested")
            self.assertEqual([c.args[0] for c in spawn.call_args_list],
                             [[str(self.player), "test-uri"]] * 3)

    def test_custom_setting_round_trip(self):
        with patch.object(app, "CONFIG_PATH", self.player.parent / "test.json"):
            cfg = app.load_config()
            cfg["settings"] = self.settings
            app.save_config(cfg)
            self.assertEqual(app.custom_player(app.load_config()["settings"]), self.player)

    def test_renamed_player_requires_matching_path(self):
        app.custom_player(self.settings)
        process = Mock()
        process.exe.return_value = str(self.player)
        self.assertTrue(app.is_player_process(process, self.player.name))
        process.exe.return_value = str(self.player.parent / "other" / self.player.name)
        self.assertFalse(app.is_player_process(process, self.player.name))
