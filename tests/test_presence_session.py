import unittest
from unittest.mock import Mock, patch

from desktop import rejoiner_gui as app


class PresenceSessionTests(unittest.TestCase):
    def test_session_and_token_are_reused_until_a_failure(self):
        watcher = app.PresenceWatcher(Mock())
        self.addCleanup(app.KILL_WAKE.remove, watcher.wake)
        denied = Mock(status_code=403, headers={"x-csrf-token": "t"})
        ok = Mock(status_code=200, headers={})
        ok.json.return_value = {"userPresences": [{"userPresenceType": 2}]}
        with patch.object(app.requests.Session, "post", side_effect=[denied, ok, ok, OSError, denied, ok]) as post:
            self.assertEqual([watcher.presence_of("c", 1), watcher.presence_of("c", 1)], [2, 2])
            self.assertEqual(post.call_count, 3)  # the token is asked for only once
            with self.assertRaises(OSError):
                watcher.presence_of("c", 1)
            self.assertFalse(watcher.sessions)
            self.assertEqual(watcher.presence_of("c", 1), 2)
