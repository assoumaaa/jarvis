"""The status display: only its own files, behind the private code, and it only listens."""

import asyncio
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from jarvis_app.web import display


class Display(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.object(display, "display_code", return_value="1234567890"):
            self.display = display.Display()
        server = await self.enterAsyncContext(
            serve(self.display.client, "127.0.0.1", 0, process_request=self.display.route)
        )
        self.origin = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"

    async def fetch(self, path):
        def get():
            with build_opener(ProxyHandler({})).open(self.origin + path, timeout=3) as response:
                return response.url, response.read()

        return await asyncio.to_thread(get)

    async def test_only_its_own_files_behind_the_code(self):
        url, page = await self.fetch("/1234567890")  # old bookmarks had no trailing slash
        self.assertTrue(url.endswith("/1234567890/"))
        self.assertIn(b"display.js", page)
        await self.fetch("/1234567890/hud.js")
        for path in (
            "/",
            "/hud.js",
            "/9999999999/",
            "/1234567890/../config/instructions.md",
            "/1234567890/profile.json",
        ):
            with self.assertRaises(HTTPError, msg=path):
                await self.fetch(path)

    async def test_it_gets_the_mode_and_level_and_can_send_nothing(self):
        async with connect(self.origin.replace("http", "ws") + "/1234567890/live", proxy=None) as ws:
            self.assertEqual(json.loads(await ws.recv()), ["off", 0])
            self.display.update("speaking", 63)
            self.assertEqual(json.loads(await ws.recv()), ["speaking", 63])
            await ws.send('{"type":"talk"}')
            with self.assertRaises(ConnectionClosed):
                await asyncio.wait_for(ws.recv(), 1)


if __name__ == "__main__":
    unittest.main()
