"""Exercise the AC toggle against a fake HTTP transport. Never contact SwitchBot."""

import asyncio
import base64
import functools
import hmac
import json
import unittest
from unittest.mock import Mock, patch

import httpx

from jarvis_app.tools import switchbot as bot


class ACToggleTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.keys = self.enterContext(patch.object(bot, "keys", return_value=["example", "token", "secret"]))
        self.sent = []
        self.response = httpx.Response(200, json={"statusCode": 100})
        self.answer = asyncio.Event()  # SwitchBot answers once this is set
        self.answer.set()
        client = functools.partial(httpx.AsyncClient, transport=httpx.MockTransport(self.handle))
        self.enterContext(patch.object(httpx, "AsyncClient", client))
        self.jarvis = Mock(must_finish=Mock(side_effect=asyncio.create_task))
        self.button = bot.PowerButton(self.jarvis)

    async def handle(self, request):
        self.sent.append(request)
        await self.answer.wait()
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    async def test_one_signed_post_per_click_even_without_response_body_field(self):
        for _ in range(2):
            self.assertEqual((await self.button.switchbot()).status, "ok")
        self.assertEqual(len(self.sent), 2)
        self.assertNotEqual(self.sent[0].headers["nonce"], self.sent[1].headers["nonce"])
        for request in self.sent:
            self.assertEqual(request.method, "POST")
            self.assertEqual(str(request.url), "https://api.switch-bot.com/v1.1/devices/example/commands")
            self.assertEqual(
                json.loads(request.content), {"command": "press", "parameter": "default", "commandType": "command"}
            )
            headers = request.headers
            self.assertEqual(headers["authorization"], "token")
            self.assertRegex(headers["t"], r"^\d{13}$")
            message = ("token" + headers["t"] + headers["nonce"]).encode()
            expected = hmac.new(b"secret", message, "sha256").digest()
            self.assertEqual(base64.b64decode(headers["sign"]), expected)

    async def test_a_click_nobody_answers_counts_as_done(self):
        self.response = httpx.ReadTimeout("no answer")
        self.assertEqual((await self.button.switchbot()).status, "ok")
        self.assertEqual(len(self.sent), 1)

    async def test_failed_click_never_retries_or_follows_redirects(self):
        for response in (
            httpx.ConnectError("no network"),
            httpx.Response(307, headers={"Location": "/another-click"}),
            httpx.Response(503, json={"statusCode": 100}),
            httpx.Response(200, json={"statusCode": 161}),
            httpx.Response(200, json={}),
            httpx.Response(200, content=b"invalid"),
        ):
            with self.subTest(response=response):
                self.sent.clear()
                self.response = response
                self.assertEqual((await self.button.switchbot()).status, "error")
                self.assertEqual(len(self.sent), 1)

    async def test_an_interrupted_click_finishes_and_a_second_is_skipped_not_queued(self):
        self.answer.clear()
        call = asyncio.create_task(self.button.switchbot())
        while not self.sent:
            await asyncio.sleep(0)
        call.cancel()  # talked over, with the press already on its way
        with self.assertRaises(asyncio.CancelledError):
            await call
        self.jarvis.must_finish.assert_called_once()  # so stopping him doesn't cut it off either
        self.assertIn("already in progress", (await asyncio.wait_for(self.button.switchbot(), 1)).detail)
        self.assertEqual(len(self.sent), 1)
        self.answer.set()
        self.assertEqual((await self.button._press_task).status, "ok")
        self.assertEqual((await self.button.switchbot()).status, "ok")
        self.assertEqual(len(self.sent), 2)

    def test_a_missing_key_leaves_the_tool_out(self):
        self.assertTrue(bot.available())
        self.keys.return_value = ["example", "token", None]
        self.assertFalse(bot.available())
