import hashlib
import os
import unittest
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

from remote import relay

PROXY = {"X-Forwarded-Proto": "https"}


def token(n):
    return f"{n:040d}"


class RelayLimitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, TRUST_TLS_PROXY="1"))
        for store in (relay.rooms, relay.codes, relay.tries):
            store.clear()
        self.client = await self.enterAsyncContext(TestClient(TestServer(relay.make_app())))

    def phone(self, room, **headers):
        return self.client.ws_connect("/ws", params={"room": room}, headers={**PROXY, **headers})

    def pc(self, n, **headers):
        return self.client.ws_connect("/ws", params={"role": "pc", "room": relay.room_of(token(n))},
                                      headers={**PROXY, "Authorization": f"Bearer {token(n)}", **headers})

    async def pair_error(self, forwarded):
        ws = await self.client.ws_connect("/ws", params={"pair": hashlib.sha256(b"x").hexdigest()},
                                          headers={**PROXY, "CF-Connecting-IP": "192.0.2.1",
                                                   "X-Forwarded-For": forwarded})
        return (await ws.receive_json())["error"]

    async def test_pairing_limit_ignores_a_made_up_address(self):
        with patch.object(relay, "ON_RENDER", True):
            errors = [await self.pair_error(f"198.51.100.{i}") for i in range(relay.PAIR_TRIES + 1)]
        self.assertIn("didn't work", errors[-2])
        self.assertIn("Too many tries", errors[-1])

    def test_ipv6_network_counts_as_one_address(self):
        class Request:
            remote = "10.0.0.1"
        with patch.object(relay, "ON_RENDER", True):
            Request.headers = {"CF-Connecting-IP": "2001:db8::1"}
            first = relay.client_ip(Request)
            Request.headers = {"CF-Connecting-IP": "2001:db8::ffff:2"}
            self.assertEqual(relay.client_ip(Request), first)
            Request.headers = {"CF-Connecting-IP": "junk"}
            self.assertEqual(relay.client_ip(Request), "10.0.0.1")
