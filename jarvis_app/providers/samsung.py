"""Local Samsung Tizen TV. Configure with python -m jarvis_app.providers.samsung IP [--pair]."""

import asyncio
import base64
import json
import socket
import ssl
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing, asynccontextmanager, suppress
from ipaddress import IPv4Address
from typing import Any
from urllib.parse import urlencode
from xml.etree import ElementTree

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import WebSocketException

from .. import store

FILE = "samsung-tv.json"
RENDER = "urn:schemas-upnp-org:service:RenderingControl:1"
REMOTE = "/api/v2/channels/samsung.remote.control"
POWER_KEY = json.dumps(
    {
        "method": "ms.remote.control",
        "params": {"Cmd": "Click", "DataOfCmd": "KEY_POWER", "Option": "false", "TypeOfRemote": "SendRemoteKey"},
    }
)
ERRORS = (OSError, ValueError, KeyError, TypeError, httpx.HTTPError, ElementTree.ParseError, WebSocketException)


async def fetch(method: str, url: str, *, timeout: float, **kwargs: Any) -> httpx.Response:
    """A request straight to the TV, never through a proxy."""
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        response = await client.request(method, url, **kwargs)

    response.raise_for_status()
    return response


async def describe(ip: str) -> dict[str, Any]:
    """What the TV at this address says about itself: its ID, model and power state."""
    return (await fetch("GET", f"http://{ip}:8001/api/v2/", timeout=1)).json()["device"]


async def discover() -> AsyncGenerator[str, None]:
    """Ask local media renderers for their addresses. Never follow a supplied URL."""
    query = (
        'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\n'
        'MX: 1\r\nST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n\r\n'
    )
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        sock.sendto(query.encode(), ("239.255.255.250", 1900))
        until = loop.time() + 1.3

        while True:
            try:
                async with asyncio.timeout_at(until):
                    reply, (ip, _) = await loop.sock_recvfrom(sock, 4096)
            except TimeoutError:
                return

            if b"samsung" in reply.lower() and IPv4Address(ip).is_private:
                yield ip


async def _power_state(ip: str, expected_id: str) -> str:
    device = await describe(ip)
    if device["duid"] != expected_id:
        raise ValueError("Different TV")

    return device["PowerState"].lower()


async def locate(config: dict[str, Any]) -> str:
    """The TV's power state. Try the saved address first. Only start discovery if it fails."""
    with suppress(*ERRORS):
        return await _power_state(config["ip"], config["id"])

    async with aclosing(discover()) as addresses:
        async for ip in addresses:
            with suppress(*ERRORS):
                state = await _power_state(ip, config["id"])
                config["ip"] = ip
                store.save(FILE, config)
                return state

    return "unknown"


async def sound(ip: str, field: str, value: int | None = None) -> int | None:
    """Read the TV's Volume or Mute, or set it when there's a value.

    Once a new value is sent we assume the TV takes it, so a missing answer only matters when reading.
    """
    action = ("Get" if value is None else "Set") + field
    desired = "" if value is None else f"<Desired{field}>{int(value)}</Desired{field}>"
    body = (
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f'<s:Body><u:{action} xmlns:u="{RENDER}"><InstanceID>0</InstanceID><Channel>Master</Channel>'
        f'{desired}</u:{action}></s:Body></s:Envelope>'
    )
    try:
        response = await fetch(
            "POST",
            f"http://{ip}:9197/upnp/control/RenderingControl1",
            headers={"Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"{RENDER}#{action}"'},
            content=body,
            timeout=2,
        )
    except httpx.ReadTimeout:
        if value is None:
            raise

        return None

    result = ElementTree.fromstring(response.content)

    if result.find(f".//{{{RENDER}}}{action}Response") is None:
        raise ValueError("Unexpected TV response")

    if value is None:
        return int(result.findtext(".//{*}Current" + field))


def wake(mac: str) -> None:
    """Send a magic packet. It can wake the TV but can't switch an already running TV off."""
    hardware = bytes.fromhex(mac.replace(":", ""))
    if len(hardware) != 6 or not any(hardware) or hardware[0] & 1:
        raise ValueError("Invalid TV address")

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(b"\xff" * 6 + hardware * 16, ("255.255.255.255", 9))


@asynccontextmanager
async def _remote(config: dict[str, Any], token: str | None = None) -> AsyncIterator[tuple[ClientConnection, Any]]:
    """Connect without sending any remote keys. Only pairing omits the token."""
    ip = config["ip"]
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False  # Samsung's device certificate doesn't name its DHCP address.
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    context.load_verify_locations(cadata=config["certificate"])
    query = {"name": base64.b64encode(b"Jarvis").decode()}

    if token is not None:
        query["token"] = token

    url = f"wss://{ip}:8002{REMOTE}?{urlencode(query)}"
    # Include the handshake in the wait so pairing fits within the voice tool timeout.
    deadline = asyncio.get_running_loop().time() + (16 if token is None else 6)
    async with connect(url, ssl=context, proxy=None, open_timeout=4, close_timeout=0.5) as ws:
        async with asyncio.timeout_at(deadline):
            while (hello := json.loads(await ws.recv()))["event"] != "ms.channel.connect":
                if hello["event"] in ("ms.channel.unauthorized", "ms.error"):
                    raise ValueError("Remote not authorized")

        yield ws, hello


async def power_off(config: dict[str, Any]) -> None:
    """Press the remote's power key once, only if this TV is on."""
    async with _remote(config, config["token"]) as (ws, _):
        # KEY_POWER toggles. Recheck the exact address after the handshake and never retry.
        if await _power_state(config["ip"], config["id"]) != "on":
            raise ValueError("TV is no longer on")

        await ws.send(POWER_KEY)
        await asyncio.sleep(0.2)


def _save(config: dict[str, Any]) -> bool:
    """Keep the TV's details, and say whether they include a pairing token."""
    store.save(FILE, config)
    if store.load(FILE, {}) != config:
        raise OSError("TV configuration was not saved")

    return bool(config.get("token"))


async def pair_remote(config: dict[str, Any]) -> bool:
    """Replace saved credentials only after the TV accepts an explicit pairing request."""
    certificate = await asyncio.to_thread(ssl.get_server_certificate, (config["ip"], 8002), timeout=3)
    paired = dict(config, certificate=certificate)
    async with _remote(paired) as (_, hello):
        paired["token"] = hello["data"]["token"]
        if not paired["token"]:
            raise ValueError("Missing pairing token")

    return _save(paired)


async def configure(ip: str, pair: bool = False) -> bool:
    """Save the TV at this address, pairing with it if asked. Returns whether a remote is paired."""
    ip = str(IPv4Address(ip))
    if not IPv4Address(ip).is_private:
        raise ValueError("A local TV address is required")

    device = await describe(ip)
    if device["type"] != "Samsung SmartTV" or device["OS"] != "Tizen":
        raise ValueError("Expected a Samsung Tizen TV")

    config = store.load(FILE, {})
    if config and config["id"] != device["duid"]:
        raise ValueError("Different TV")

    config.update(ip=ip, id=device["duid"], mac=device["wifiMac"])
    return await pair_remote(config) if pair else _save(config)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ip")
    parser.add_argument("--pair", action="store_true", help="Show the Allow prompt on the TV")
    args = parser.parse_args()

    try:
        paired = asyncio.run(configure(args.ip, args.pair))
    except ERRORS as error:
        raise SystemExit(f"TV setup failed ({type(error).__name__}).") from None

    print("TV remote paired." if paired else "TV configured. Remote pairing pending.")
