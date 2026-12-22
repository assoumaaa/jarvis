"""Exercise the AC toggle against a fake HTTP transport. Never contact SwitchBot."""

import base64
import hmac
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from jarvis_app.tools import switchbot as bot


class ACToggleTest(unittest.TestCase):
    def setUp(self):
        self.config = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.config / "bot").write_text("example\n")
        (self.config / "credentials.json").write_text('["token", "secret"]')
        self.enterContext(patch.object(bot, "CONFIG", self.config))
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

    def test_invalid_credentials_do_not_send_any_command(self):
        for keys in (["token", None], ["token"], {"token": "x", "secret": "y"}, "ab"):
            with self.subTest(keys=keys):
                (self.config / "credentials.json").write_text(json.dumps(keys))
                self.assertIn("unconfirmed", bot.switchbot().context)
                self.assertFalse(self.sent)
