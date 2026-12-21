import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from desktop import rejoiner_gui as app


class ClientChangeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.monitor = app.ClientChanges(self.root, self.root)
        self.log = self.root / "0.751.0.7511602_20261221T175928Z_Player_5C50B_last.log"
        self.ui = Mock(client_notices={}, pending_client_changes=[])
        self.ui.cfg = {"discord": app.discord_cfg({"webhook": "encrypted", "mention": "123456789012345678"})}
        self.ui.shown_name.return_value = "Account 1"

    def test_force_and_channel_are_not_replayed(self):
        self.log.write_bytes(b"[FLog::UpdateController] Update mode is chosen as FORCE.\n")
        self.assertEqual(self.monitor.scan({}), [])
        with self.log.open("ab") as f:
            f.write(b"[FLog::Output] RobloxChannel has been set to ztestthread")
        self.assertEqual(self.monitor.scan({}), [])
        with self.log.open("ab") as f:
            f.write(b"convertpc\n[FLog::UpdateController] Update mode is chosen as FORCE.\n"
                    b'[FLog::UpdateController] version response: {"version":"0.751.234.7511602","secret":"private"}\n'
                    b"[FLog::UpdateController] Update check thread: updateRequired TRUE\n")
        messages = self.monitor.scan({})
        self.assertEqual(len(messages), 2)
        self.assertIn("ztestthreadconvertpc", messages[0])
        self.assertIn("forced", messages[1])
        self.assertIn("0.751.234.7511602", messages[1])
        self.assertNotIn("private", str(messages))
        self.assertEqual(self.monitor.scan({}), [])

    def test_production_and_chat_are_quiet(self):
        self.monitor.scan({})
        self.log.write_text("[FLog::ClientRunInfo] The channel is production\n"
                            "[FLog::Chat] Update mode is chosen as FORCE.\n"
                            "[FLog::UpdateController] Update check thread: updateRequired FALSE\n")
        self.assertEqual(self.monitor.scan({}), [])

    def test_background_update_and_skip(self):
        self.monitor.scan({})
        self.log.write_text("[FLog::UpdateController] Update check thread: updateRequired TRUE\n"
                            "[FLog::UpdateController] Update mode is chosen as SKIP.\n")
        self.assertEqual(self.monitor.scan({}), [])
        with self.log.open("a") as f:
            f.write("[FLog::UpdateController] Update mode is chosen as BACKGROUND.\n")
        self.assertIn("background update", str(self.monitor.scan({})))

    def test_installer_events_and_files(self):
        self.monitor.scan({})
        log = self.root / "RobloxPlayerInstaller_559B1.log"
        folder = self.root / "version-0123456789abcdef"
        folder.mkdir()
        exe = folder / "RobloxPlayerBeta.exe"
        dll = folder / "RobloxPlayerBeta.dll"
        exe.touch()
        dll.touch()
        log.write_text("[FLog::DesktopInstaller] Reporting Installer Start\n"
                       f"[FLog::DesktopInstaller] Launcher set to: {exe}\n"
                       "[FLog::DesktopInstaller] Found 5 processes matching the filename RobloxPlayerBeta.exe\n")
        notices = str(self.monitor.scan({}))
        self.assertIn("5 open", notices)
        self.assertIn("default player", notices)
        self.assertNotIn(str(self.root), notices)
        dll.write_bytes(b"changed")
        self.assertIn("DLL changed", str(self.monitor.scan({})))
        exe.unlink()
        self.assertIn("player removed", str(self.monitor.scan({})))
        self.assertEqual(self.monitor.scan({}), [])

    def test_grouped_alert_masks_names_and_suppresses_repeats(self):
        for _ in range(2):
            app.App.client_change(self.ui, "RealName", "Blocked a launch.")
            app.App.client_change(self.ui, None, "Installer started.")
        self.ui.after.assert_called_once()
        app.App.flush_client_changes(self.ui)
        self.ui.discord_alert.assert_called_once_with("client_change", None,
                                                      "Account 1 — Blocked a launch.\nInstaller started.")

    def test_existing_opt_out_and_pings(self):
        self.assertFalse(app.discord_cfg({"events": {"roblox_update": False}})["events"]["client_change"])
        cfg = self.ui.cfg["discord"]
        with patch.object(app, "decrypt_cookie", return_value="mock"):
            for mention, key in [("123456789012345678", "users"), ("&123456789012345678", "roles")]:
                cfg["mention"] = mention
                app.App.discord_alert(self.ui, "client_change", None, "Forced update")
                payload = self.ui.discord_alerts.send.call_args.args[1]
                self.assertEqual(payload["allowed_mentions"], {key: ["123456789012345678"]})
            cfg["events"]["client_change"] = False
            app.App.discord_alert(self.ui, "client_change", None, "Forced update")
            self.assertEqual(self.ui.discord_alerts.send.call_count, 2)

    def test_same_version_new_build(self):
        app.App.roblox_version_seen(self.ui, "1.2.3.4", "first")
        self.ui.discord_alert.assert_not_called()
        app.App.roblox_version_seen(self.ui, "1.2.3.4", "second")
        app.App.roblox_version_seen(self.ui, "1.2.3.4", "second")
        self.ui.discord_alert.assert_called_once()
