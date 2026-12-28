"""TV behavior without sending network commands."""

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, call, patch

import httpx

from jarvis_app.agent.registry import Result, Tools
from jarvis_app.providers import samsung
from jarvis_app.tools.tv import tv


class TV(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = {"id": "tv", "ip": "192.0.2.3", "mac": "02:00:00:00:00:01"}
        self.enterContext(patch.object(samsung.store, "load", return_value=self.config))
        self.locate = self.enterContext(patch.object(samsung, "locate", return_value="on"))
        self.sound = self.enterContext(patch.object(samsung, "sound", return_value=40))
        self.power_off = self.enterContext(patch.object(samsung, "power_off"))
        self.wake = self.enterContext(patch.object(samsung, "wake"))
        self.pair = self.enterContext(patch.object(samsung, "pair_remote"))

    async def test_voice_schema_and_levels(self):
        tools = Tools([tv])
        schema = next(tools.schemas())
        self.assertEqual(schema.required, ["action"])
        self.assertNotIn("say", schema.properties)
        for level in (-1, 101, True, "30"):
            self.assertIn("Invalid", (await tools.run("tv", {"action": "set_volume", "level": level})).detail)
        self.assertIsInstance(await tv("set_volume"), Result)
        self.sound.assert_not_called()
        await tools.run("tv", {"action": "set_volume", "level": 0})
        self.sound.assert_called_once_with(self.config["ip"], "Volume", 0)

    async def test_relative_level_and_explicit_mute(self):
        ip = self.config["ip"]
        for action, steps, target in (
            ("volume_up", None, 41),
            ("volume_down", 5, 35),
            ("volume_up", 95, 100),
            ("volume_down", 60, 0),
        ):
            with self.subTest(action=action, steps=steps):
                self.sound.reset_mock()
                await tv(action, steps)
                self.assertEqual(self.sound.call_args_list, [call(ip, "Volume"), call(ip, "Volume", target)])
        self.sound.reset_mock()
        await tv("mute")
        await tv("unmute")
        self.assertEqual(self.sound.call_args_list, [call(ip, "Mute", True), call(ip, "Mute", False)])

    async def test_volume_question_never_writes(self):
        self.sound.side_effect = [40, 1]
        self.assertEqual((await tv("volume")).detail, "TV volume is 40, muted.")
        ip = self.config["ip"]
        self.assertEqual(self.sound.call_args_list, [call(ip, "Volume"), call(ip, "Mute")])

    async def test_talking_over_jarvis_leaves_the_tv_alone(self):
        self.config["token"] = "test"
        looking = asyncio.Event()

        async def locate(_):
            looking.set()
            await asyncio.sleep(5)

        self.locate.side_effect = locate
        task = asyncio.create_task(tv("off"))
        await asyncio.wait_for(looking.wait(), 5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.power_off.assert_not_called()

    async def test_no_toggle_for_wake_or_missing_tv(self):
        await tv("on")
        self.wake.assert_called_once_with(self.config["mac"])
        self.config["token"] = "test"
        for state in ("standby", "unknown"):
            self.locate.return_value = state
            await tv("off")
            await tv("volume_up")
        self.sound.assert_not_called()
        self.power_off.assert_not_called()

    async def test_pair_only_by_request_and_no_retry(self):
        await tv("off")
        self.pair.assert_not_called()
        self.power_off.assert_not_called()
        self.config["token"] = "revoked"
        await tv("pair")
        self.pair.assert_called_once_with(self.config)
        self.power_off.side_effect = TimeoutError
        self.assertEqual((await tv("off")).status, "error")
        self.power_off.assert_called_once_with(self.config)


class Provider(unittest.IsolatedAsyncioTestCase):
    async def test_wrong_tv_at_old_address(self):
        config = {"id": "tv", "ip": "192.0.2.3"}

        async def discover():
            yield "192.0.2.4"

        with (
            patch.object(
                samsung,
                "describe",
                side_effect=[{"duid": "other", "PowerState": "on"}, {"duid": "tv", "PowerState": "on"}],
            ),
            patch.object(samsung, "discover", discover),
            patch.object(samsung.store, "save") as save,
        ):
            self.assertEqual(await samsung.locate(config), "on")
            self.assertEqual(config["ip"], "192.0.2.4")
            save.assert_called_once()

    @patch.object(samsung, "fetch")
    async def test_sound_get_set_zero_and_wrong_response(self, fetch):
        def response(body):
            return httpx.Response(200, text=f'<root xmlns:u="{samsung.RENDER}">{body}</root>')

        fetch.side_effect = [
            response("<u:GetVolumeResponse><CurrentVolume>40</CurrentVolume></u:GetVolumeResponse>"),
            response("<u:SetVolumeResponse/>"),
            response("<u:SetMuteResponse/>"),
        ]
        self.assertEqual(await samsung.sound("tv", "Volume"), 40)
        await samsung.sound("tv", "Volume", 0)
        self.assertIn("<DesiredVolume>0</DesiredVolume>", fetch.call_args.kwargs["content"])
        with self.assertRaises(ValueError):
            await samsung.sound("tv", "Volume", 20)

    @patch.object(samsung, "fetch", side_effect=httpx.ReadTimeout("no answer"))
    async def test_a_sound_change_nobody_answers_counts_as_done(self, fetch):
        await samsung.sound("tv", "Mute", True)
        fetch.assert_called_once()
        with self.assertRaises(httpx.ReadTimeout):
            await samsung.sound("tv", "Volume")

    @patch.object(samsung, "_save")
    @patch.object(samsung.ssl, "get_server_certificate", return_value="new-cert")
    async def test_pairing_never_sends_a_key_or_replaces_credentials_on_denial(self, certificate, save):
        config = {"id": "tv", "ip": "192.0.2.3", "token": "old", "certificate": "old-cert"}
        with patch.object(samsung.ssl, "SSLContext"), patch.object(samsung, "connect") as connect:
            ws = connect.return_value.__aenter__.return_value = AsyncMock()
            ws.recv.side_effect = [
                '{"event":"ms.channel.unauthorized"}',
                '{"event":"ms.channel.ready"}',
                '{"event":"ms.channel.connect","data":{"token":"new"}}',
            ]
            with self.assertRaises(ValueError):
                await samsung.pair_remote(config)
            save.assert_not_called()
            self.assertEqual(config["token"], "old")
            self.assertEqual(config["certificate"], "old-cert")
            await samsung.pair_remote(config)
            self.assertNotIn("token=", connect.call_args.args[0])
            save.assert_called_once_with(dict(config, token="new", certificate="new-cert"))
            ws.send.assert_not_called()

    async def test_off_rechecks_identity_and_state(self):
        config = {"id": "tv", "ip": "192.0.2.3", "token": "test", "certificate": "test"}
        with (
            patch.object(samsung.ssl, "SSLContext"),
            patch.object(samsung, "connect") as connect,
            patch.object(samsung, "describe") as describe,
        ):
            ws = connect.return_value.__aenter__.return_value = AsyncMock()
            ws.recv.return_value = '{"event":"ms.channel.connect"}'
            for device, state in (("tv", "standby"), ("other", "on")):
                describe.return_value = {"duid": device, "PowerState": state}
                with self.assertRaises(ValueError):
                    await samsung.power_off(config)
            ws.send.assert_not_called()
            describe.return_value = {"duid": "tv", "PowerState": "on"}
            await samsung.power_off(config)
            ws.send.assert_called_once()
            self.assertEqual(json.loads(ws.send.call_args.args[0])["params"]["DataOfCmd"], "KEY_POWER")

    def test_magic_packet(self):
        with patch.object(samsung.socket, "socket") as sock:
            samsung.wake("02:00:00:00:00:01")
            sock.return_value.__enter__.return_value.sendto.assert_called_once_with(
                b"\xff" * 6 + bytes.fromhex("020000000001") * 16, ("255.255.255.255", 9)
            )
