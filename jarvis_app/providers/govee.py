"""Govee lamps: over the LAN when they answer a scan, otherwise through Govee's cloud API."""

import asyncio
import json
import socket
import subprocess
import time
from contextlib import suppress
from typing import Any

import httpx

from ..settings import secret

CLOUD = "https://openapi.api.govee.com/router/api/v1/device/control"
RESCAN = 300  # seconds


async def scan() -> dict[str, str]:
    """LAN-enabled lamps: device id -> IP. Needs Local Network access for the app running Jarvis."""
    found = {}
    loop = asyncio.get_running_loop()
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listen,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out,
    ):
        listen.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listen.bind(("", 4002))
        listen.setblocking(False)

        for _ in range(5):  # a packet can get lost, so ask a few times
            out.sendto(b'{"msg":{"cmd":"scan","data":{"account_topic":"reserve"}}}', ("239.255.255.250", 4001))
            with suppress(TimeoutError):
                async with asyncio.timeout(0.3):
                    while True:
                        data, addr = await loop.sock_recvfrom(listen, 4096)
                        with suppress(ValueError, KeyError, TypeError):
                            found[json.loads(data)["msg"]["data"]["device"]] = addr[0]

    return found


class Govee:
    """Changes lamps, each over whichever way reaches it.

    It remembers which lamps answered on the network and keeps one connection to Govee's cloud open, because
    finding lamps and setting up a connection both take about a second.
    """

    def __init__(self) -> None:
        """Start with no lamps found and no connection."""
        self._found: dict[str, str] = {}  # device id -> IP, from the last scan
        self._scanned: float | None = None  # when that scan began
        self._scan_task: asyncio.Task[None] | None = None
        self._cloud: httpx.AsyncClient | None = None

    def addresses(self) -> dict[str, str]:
        """The LAN lamps as last seen. A scan takes over a second, so an old one is renewed in the background."""
        if self._scanned is None or time.monotonic() - self._scanned >= RESCAN:
            self._scanned = time.monotonic()
            self._scan_task = asyncio.create_task(self._rescan())

        return self._found

    async def change(
        self, lamp: dict[str, Any], power: str = "", brightness: int = 0, rgb: list[int] | None = None, kelvin: int = 0
    ) -> tuple[str, str]:
        """Change one lamp.

        Returns:
            A status for the model, and what happened.
        """
        if power == "off":
            brightness, rgb, kelvin = 0, None, 0

        if kelvin:
            low, high = lamp["kelvin"]
            kelvin = max(low, min(high, kelvin))

        ip = self.addresses().get(lamp["device"])
        if ip:
            try:
                self._over_lan(ip, power, brightness, rgb, kelvin)
            except OSError as error:
                return "error", f"{lamp['name']}: the network failed ({type(error).__name__})."

            return "ok", f"{lamp['name']}: done."

        status, detail = await self._through_cloud(lamp, power, brightness, rgb, kelvin)
        return status, f"{lamp['name']}: {detail}"

    async def _rescan(self) -> None:
        """Scan again. Without a network there are none, and the cloud takes over."""
        try:
            self._found = await scan()
        except OSError:
            self._found = {}

    def _over_lan(self, ip: str, power: str, brightness: int, rgb: list[int] | None, kelvin: int) -> None:
        """Send a lamp its changes over the network, one packet each.

        The lamp never answers these, so once they're sent we assume it got them.
        """
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:

            def send(cmd: str, **data: Any) -> None:
                sock.sendto(json.dumps({"msg": {"cmd": cmd, "data": data}}).encode(), (ip, 4003))

            if power:
                send("turn", value=int(power == "on"))

            if rgb or kelvin:
                r, g, b = rgb or (0, 0, 0)
                send("colorwc", color={"r": r, "g": g, "b": b}, colorTemInKelvin=kelvin)

            if brightness:
                send("brightness", value=brightness)

    async def _through_cloud(
        self, lamp: dict[str, Any], power: str, brightness: int, rgb: list[int] | None, kelvin: int
    ) -> tuple[str, str]:
        """Send a lamp its changes through Govee's cloud, one request each.

        Once a request is sent, we assume the lamp gets it and go on to the next change. The first one that Govee
        refuses, or that can't be sent, ends it.
        """
        changes = [
            ("on_off", "powerSwitch", int(power == "on")) if power else None,
            ("color_setting", "colorRgb", int.from_bytes(bytes(rgb), "big")) if rgb else None,
            ("color_setting", "colorTemperatureK", kelvin) if kelvin else None,
            ("range", "brightness", brightness) if brightness else None,
        ]
        for kind, instance, value in filter(None, changes):
            capability = {"type": "devices.capabilities." + kind, "instance": instance, "value": value}
            payload = {"sku": lamp["sku"], "device": lamp["device"], "capability": capability}
            try:
                client = await self._connection()
                response = await client.post(CLOUD, json={"requestId": "jarvis", "payload": payload})
                if response.json().get("code") != 200:
                    return "error", f"Govee refused the {instance} change."
            except httpx.ReadTimeout:
                pass  # the request went out and only the answer is missing, so this change counts as done
            except (httpx.HTTPError, ValueError, subprocess.TimeoutExpired) as error:
                return "unknown", f"Govee's cloud failed ({type(error).__name__})."

        return "ok", "done."

    async def _connection(self) -> httpx.AsyncClient:
        """The connection to Govee's cloud, opened by the first lamp that needs it."""
        if self._cloud is None:
            key = await asyncio.to_thread(secret, "jarvis-govee-api-key")  # in a thread: the Keychain can be slow
            # Another lamp may have got here first during that wait.
            self._cloud = self._cloud or httpx.AsyncClient(
                timeout=10, limits=httpx.Limits(keepalive_expiry=300), headers={"Govee-API-Key": key or ""}
            )

        return self._cloud
