"""Exercise the AC toggle against a fake HTTP transport. Never contact SwitchBot."""

import base64
import hmac
import json
import unittest
from unittest.mock import patch

import httpx

from jarvis_app.tools import switchbot as bot


class ACToggleTest(unittest.TestCase):
    def setUp(self):
        self.keys = self.enterContext(patch.object(bot, "keys", return_value=["example", "token", "secret"]))
        self.sent = []
        self.response = httpx.Response(200, json={"statusCode": 100})
        client = self.enterContext(httpx.Client(transport=httpx.MockTransport(self.handle)))
        self.enterContext(patch.object(httpx, "post", client.post))

    def handle(self, request):
        self.sent.append(request)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def test_one_signed_post_per_click_even_without_response_body_field(self):
        for _ in range(2):
            self.assertEqual(bot.switchbot().spoken, "Click sent.")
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

    def test_uncertain_click_never_retries_or_follows_redirects(self):
        for response in (
            httpx.ReadTimeout("no answer"),
            httpx.Response(307, headers={"Location": "/another-click"}),
            httpx.Response(503, json={"statusCode": 100}),
            httpx.Response(200, json={"statusCode": 161}),
            httpx.Response(200, json={}),
            httpx.Response(200, content=b"invalid"),
        ):
            with self.subTest(response=response):
                self.sent.clear()
                self.response = response
                self.assertIn("unconfirmed", bot.switchbot().context)
                self.assertEqual(len(self.sent), 1)

    def test_overlapping_click_is_skipped_not_queued(self):
        with bot._pressing:
            self.assertIn("already in progress", bot.switchbot().spoken)
        self.assertFalse(self.sent)
        self.assertEqual(bot.switchbot().spoken, "Click sent.")

    def test_a_missing_key_leaves_the_tool_out(self):
        self.assertTrue(bot.available())
        self.keys.return_value = ["example", "token", None]
        self.assertFalse(bot.available())
