import queue
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from desktop import rejoiner_gui as app


class FastDetectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "player.log"
        self.path.write_bytes(b"userid:42\nsetStage: (stage:UGCGame)\n")
        self.acc = dict(name="Player", id="a", enabled=True, cookie="dummy")
        self.ui = Mock()
        self.ui.snapshot_accounts.return_value = [self.acc]
        self.ui.patterns.return_value = [re.compile(p, re.I) for p in app.DEFAULT_PATTERNS]
        self.engine = self.ui.engine = app.Engine(self.ui)
        self.st = self.engine.st("a")
        self.st.update(uid=42, pid=101, watching=101, log_path=self.path,
                       log_pos=self.path.stat().st_size, in_game=True)
        self.w = app.PresenceWatcher(self.ui)
        self.addCleanup(app.KILL_WAKE.remove, self.w.wake)
        self.w.uids["dummy"] = 42
        for name, result in [("game_windows", [(1234, 101)]), ("roblox_pids", {101}), ("is_alive", True),
                             ("find_log_for_pid", self.path), ("kill", None)]:
            mock = patch.object(app, name, return_value=result)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)
        self.w.scan()
        self.ui.post.reset_mock()

    def test_channel_ping_identifies_account_and_return_to_production(self):
        for channel in ("ztestthreadconvertpc", "production"):
            path = self.path.with_name(f"0.751.0.7511602_{channel}.log")
            path.write_text(f"[FLog::ClientRunInfo] The channel is {channel}\n"
                            "userid:42\nsetStage: (stage:UGCGame)\n")
            self.find_log_for_pid.return_value = path
            self.w.windows.clear()
            self.w.scan()
            self.w.scan()
        changes = [c.args for c in self.ui.post.call_args_list if c.args[0] == "client_change"]
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[0][1], "Player")
        self.assertIn("ztestthreadconvertpc", changes[0][2])
        self.assertIn("to production", changes[1][2])

    def test_join_before_first_user_id_on_initial_scan(self):
        self.w.windows.clear()
        self.path.write_bytes(b"setStage: (stage:UGCGame)\n! Joining game\n" + b"x"*367 + b"\nuserid:42\n")
        self.w.scan()
        self.assertEqual(self.w.last["a"], "game")

    def test_join_survives_late_and_split_identity(self):
        self.w.windows.clear()
        self.path.write_bytes(b"! Joining game\n" + b"x"*400)
        self.w.scan()
        for part in (b"\nuserid:4", b"2\n"):
            with self.path.open("ab") as f:
                f.write(part)
            self.w.scan()
        self.assertEqual(self.w.last["a"], "game")
        self.ui.post.assert_any_call("presence", "a", "game")

    def test_tray_switch_does_not_inherit_previous_game(self):
        self.w.windows.clear()
        self.path.write_bytes(b"userid:99\n! Joining game\nuserid:42\n")
        self.w.scan()
        self.assertEqual(self.w.last["a"], "online")
        with self.path.open("ab") as f:
            f.write(b"! Joining game\nuserid:42\n")
        self.w.scan()
        self.assertEqual(self.w.last["a"], "game")

    def test_normal_close_overrides_stale_network_and_reopen(self):
        self.game_windows.return_value = []
        self.is_alive.return_value = False
        self.w.remote[42] = (time.monotonic(), "game")
        self.w.scan()
        self.assertEqual(self.w.last["a"], "offline")
        self.assertIsNone(self.w.last_pid["a"])
        self.ui.post.assert_any_call("alert", "crash", "Player", None)
        self.assertTrue(self.engine.wake.is_set())
        self.w.remote[42] = (time.monotonic(), "game")
        self.w.scan()
        self.assertEqual(self.w.last["a"], "offline")
        self.game_windows.return_value = [(2345, 102)]
        self.is_alive.return_value = True
        self.w.scan()
        self.assertEqual(self.w.last["a"], "game")
        self.assertEqual(self.w.last_pid["a"], 102)

    def test_confirmed_rejoin_does_not_wait_for_launch_cooldown(self):
        self.st.update(down=True, awaiting=True, in_game=False, next_try=time.time()+20)
        with self.path.open("ab") as f:
            f.write(b"setStage: (stage:UGCGame)\n")
        self.w.scan()
        self.engine.wait_for_changes(0.05)
        self.w.scan()
        self.assertFalse(self.st["down"])
        alerts = [c for c in self.ui.post.call_args_list if c.args[0] == "alert"]
        self.assertEqual(alerts, [call("alert", "rejoin_success", "Player")])
        self.kill.assert_not_called()

    def test_close_while_network_is_blocked(self):
        blocked, release, offline = threading.Event(), threading.Event(), threading.Event()

        def slow_lookup(cookie):
            blocked.set()
            release.wait(5)
            return {"id": 43, "name": "Other"}

        def posted(*event):
            if event == ("presence", "a", "offline"):
                offline.set()

        self.ui.post.side_effect = posted
        self.ui.snapshot_accounts.return_value.append(dict(self.acc, id="b", cookie="other"))
        with patch.object(app, "get_user", side_effect=slow_lookup), \
                patch.object(app, "clear_roblox_tray", return_value=0):
            self.w.start()
            try:
                self.assertTrue(blocked.wait(2))
                self.game_windows.return_value = []
                self.assertTrue(offline.wait(1))
            finally:
                self.w.stop_evt.set()
                self.w.network_wake.set()
                self.w.wake.set()
                release.set()
                self.w.join(2)

    def test_split_disconnect_once_before_cooldown_and_restart(self):
        self.st["next_try"] = time.time() + 20
        with self.path.open("ab") as f:
            f.write(b"Error Co")
        self.w.scan()
        with self.path.open("ab") as f:
            f.write(b"de: 277\nsetStage: (stage:LuaApp)\n")
        self.w.scan()
        self.w.scan()
        self.assertFalse(self.engine.wake.is_set())
        self.assertEqual(self.w.last["a"], "online")
        alert = call("alert", "disconnect", "Player", "Error Code: 277")
        self.assertIn(alert, self.ui.post.call_args_list)
        self.st["next_try"] = 0
        self.w.scan()
        self.assertTrue(self.engine.wake.is_set())
        with patch.object(self.engine, "wait", return_value=False):
            self.engine.wait_for_changes(0.05)
        self.kill.assert_called_once_with(101)
        self.assertEqual([c for c in self.ui.post.call_args_list if c.args[0] == "alert"], [alert])

    def test_no_alert_for_old_disconnect_or_disabled_account(self):
        self.path.write_bytes(b"userid:42\nError Code: 277\nsetStage: (stage:UGCGame)\n")
        self.w.windows.clear()
        self.w.scan()
        self.acc["enabled"] = False
        with self.path.open("ab") as f:
            f.write(b"Error Code: 267\n")
        self.w.scan()
        self.assertFalse(self.engine.wake.is_set())
        self.assertFalse(any(c.args[0] == "alert" for c in self.ui.post.call_args_list))

    SPAM = (b"2026-12-24T13:04:51.906Z,1.9,4860,6 [FLog::Error] Exception caught in FunctionScriptSlotImpl. "
            b"Not enough resources to create a thread for callback execution\n")
    IDLE_KICK = (b"2026-12-24T13:04:51.906Z,1.9,4860,6,Info [DFLog::NetworkClient] Client:Disconnect setting "
                 b"replicator disconnect reason to 278\n")

    def test_idle_kick_after_running_out_of_memory(self):
        with patch.object(app, "LOG_CHUNK", 1000), self.path.open("ab") as f:
            f.write(self.SPAM * 50 + self.IDLE_KICK + self.SPAM * 50)
            f.flush()
            self.w.scan()
        self.assertEqual(self.w.last["a"], "online")
        self.ui.post.assert_any_call("alert", "disconnect", "Player", "Error Code: 278")
        with patch.object(self.engine, "restart") as restart:
            self.engine.check_account(self.acc)
        restart.assert_called_once()

    def test_start_closes_a_game_that_was_kicked_long_ago(self):
        for line, closed in ((self.IDLE_KICK, True), (b"", False),
                             (self.IDLE_KICK.replace(b"278", b"285"), False)):
            with self.subTest(line=line), patch.object(app, "LOG_CHUNK", 1000):
                self.kill.reset_mock()
                self.st.update(pid=None, in_game=False, log_pos=0)
                self.path.write_bytes(b"! Joining game\nuserid:42\nsetStage: (stage:UGCGame)\n"
                                      + self.SPAM * 50 + line + self.SPAM * 50)
                app._log_uids.clear()
                with patch.object(self.engine, "wait", return_value=False):
                    self.engine.adopt_existing()
                self.assertEqual(self.kill.called, closed)
                self.assertEqual(self.st["in_game"], not closed)
                if not closed:
                    self.assertEqual(self.st["log_pos"], self.path.stat().st_size)

    def test_log_userid_reads_only_new_lines(self):
        with patch.object(app, "LOG_CHUNK", 16):
            for text, uid in ((b"userid:4", 4), (b"2\n", 42), (self.SPAM, 42), (b"userid:99\n", 99)):
                with self.path.with_name("new.log").open("ab") as f:
                    f.write(text)
                self.assertEqual(app.log_userid(self.path.with_name("new.log")), uid)
            self.path.with_name("new.log").write_bytes(b"userid:7\n")
            self.assertEqual(app.log_userid(self.path.with_name("new.log")), 7)
            self.st["uid"] = 42
            self.path.write_bytes(b"userid:42\n" + self.SPAM + b"userid:42\nx\n")
            self.assertEqual(self.engine.launch_log_start(self.st), 10 + len(self.SPAM))

    def test_quick_status_only_exposes_dots(self):
        self.ui.presence = {"a": "online", "deleted": "game"}
        web = app.WebView(self.ui, "https://example.org", "test")
        self.assertEqual(web.handle({"op": "dots"}, {"role": "view"}),
                         (200, {"dots": {"a": "online"}}))

    def test_no_fixed_delay_between_webhooks(self):
        sender = app.DiscordAlerts.__new__(app.DiscordAlerts)
        sender.q = Mock()
        sender.q.get.side_effect = [("hook", {}, None), ("hook", {}, None), queue.Empty]
        with patch.object(app.requests, "Session") as session, patch.object(app.time, "sleep") as sleep:
            session.return_value.post.return_value = Mock(ok=True, status_code=204, headers={})
            with self.assertRaises(queue.Empty):
                sender.run()
            self.assertEqual(session.return_value.post.call_count, 2)
            sleep.assert_not_called()

    def test_rate_limit_and_reset_are_respected(self):
        sender = app.DiscordAlerts.__new__(app.DiscordAlerts)
        sender.q = Mock()
        sender.q.get.side_effect = [("hook", {}, None), queue.Empty]
        limited = Mock(status_code=429)
        limited.json.return_value = {"retry_after": 0.45}
        sent = Mock(ok=True, status_code=204, headers={
            "X-RateLimit-Remaining": "0", "X-RateLimit-Reset-After": "0.75"})
        with patch.object(app.requests, "Session") as session, patch.object(app.time, "sleep") as sleep:
            session.return_value.post.side_effect = [limited, sent]
            with self.assertRaises(queue.Empty):
                sender.run()
            self.assertEqual(sleep.call_args_list, [call(0.45), call(0.75)])
