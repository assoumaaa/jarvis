"""Local Samsung Tizen TV. Configure with python -m jarvis_app.providers.samsung IP [--pair]."""

import base64
import json
import socket
import ssl
import time
from contextlib import contextmanager
from ipaddress import IPv4Address
from itertools import chain
from urllib.parse import urlencode
from xml.etree import ElementTree

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from .. import store
from ..agent.deadline import remaining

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


def describe(ip):
    response = httpx.get(f"http://{ip}:8001/api/v2/", timeout=remaining(1), trust_env=False)
    response.raise_for_status()
    return response.json()["device"]


def discover():
    """Ask local media renderers for their addresses. Never follow a supplied URL."""
    query = (
        'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\n'
        'MX: 1\r\nST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n\r\n'
    )
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        remaining()
        sock.sendto(query.encode(), ("239.255.255.250", 1900))
        until = time.monotonic() + 1.3

        while time.monotonic() < until:
            sock.settimeout(remaining(max(0.01, until - time.monotonic())))
            try:
                reply, (ip, _) = sock.recvfrom(4096)
            except TimeoutError:
                return

            if b"samsung" in reply.lower() and IPv4Address(ip).is_private:
                yield ip


def _power_state(ip, expected_id):
    device = describe(ip)
    if device["duid"] != expected_id:
        raise ValueError("Different TV")

    return device["PowerState"].lower()


def locate(config):
    """Try the saved address first. Only start discovery if it fails."""
    for ip in chain([config["ip"]], discover()):
        try:
            state = _power_state(ip, config["id"])
        except ERRORS:
            continue

        if ip != config["ip"]:
            config["ip"] = ip
            store.save(FILE, config)

        return state

    return "unknown"


def sound(ip, field, value=None):
    action = ("Get" if value is None else "Set") + field
    desired = "" if value is None else f"<Desired{field}>{int(value)}</Desired{field}>"
    body = (
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f'<s:Body><u:{action} xmlns:u="{RENDER}"><InstanceID>0</InstanceID><Channel>Master</Channel>'
        f'{desired}</u:{action}></s:Body></s:Envelope>'
    )
    response = httpx.post(
        f"http://{ip}:9197/upnp/control/RenderingControl1",
        headers={"Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"{RENDER}#{action}"'},
        content=body,
        timeout=remaining(2),
        trust_env=False,
    )
    response.raise_for_status()
    result = ElementTree.fromstring(response.content)

    if result.find(f".//{{{RENDER}}}{action}Response") is None:
        raise ValueError("Unexpected TV response")

    if value is None:
        return int(result.findtext(".//{*}Current" + field))


def wake(mac):
    # A magic packet can wake the TV but can't switch an already running TV off.
    hardware = bytes.fromhex(mac.replace(":", ""))
    if len(hardware) != 6 or not any(hardware) or hardware[0] & 1:
        raise ValueError("Invalid TV address")

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        remaining()
        sock.sendto(b"\xff" * 6 + hardware * 16, ("255.255.255.255", 9))


@contextmanager
def _remote(config, token=None):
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
    deadline = time.monotonic() + (16 if token is None else 6)
    with connect(url, ssl=context, proxy=None, open_timeout=remaining(4), close_timeout=0.5) as ws:
        while True:
            hello = json.loads(ws.recv(timeout=remaining(max(0, deadline - time.monotonic()))))
            event = hello["event"]
            if event == "ms.channel.connect":
                break

            if event in ("ms.channel.unauthorized", "ms.error") or time.monotonic() >= deadline:
                raise ValueError("Remote not authorized")

        yield ws, hello


def power_off(config):
    with _remote(config, config["token"]) as (ws, _):
        # KEY_POWER toggles. Recheck the exact address after the handshake and never retry.
        if _power_state(config["ip"], config["id"]) != "on":
            raise ValueError("TV is no longer on")

        remaining()
        ws.send(POWER_KEY)
        time.sleep(0.2)


def _save(config):
    store.save(FILE, config)
    if store.load(FILE, {}) != config:
        raise OSError("TV configuration was not saved")

    return bool(config.get("token"))


def pair_remote(config):
    """Replace saved credentials only after the TV accepts an explicit pairing request."""
    certificate = ssl.get_server_certificate((config["ip"], 8002), timeout=remaining(3))
    paired = dict(config, certificate=certificate)
    with _remote(paired) as (_, hello):
        paired["token"] = hello["data"]["token"]
        if not paired["token"]:
            raise ValueError("Missing pairing token")

    return _save(paired)


def configure(ip, pair=False):
    ip = str(IPv4Address(ip))
    if not IPv4Address(ip).is_private:
        raise ValueError("A local TV address is required")

    device = describe(ip)
    if device["type"] != "Samsung SmartTV" or device["OS"] != "Tizen":
        raise ValueError("Expected a Samsung Tizen TV")

    config = store.load(FILE, {})
    if config and config["id"] != device["duid"]:
        raise ValueError("Different TV")

    config.update(ip=ip, id=device["duid"], mac=device["wifiMac"])
    return pair_remote(config) if pair else _save(config)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ip")
    parser.add_argument("--pair", action="store_true", help="Show the Allow prompt on the TV")
    args = parser.parse_args()

    try:
        paired = configure(args.ip, args.pair)
    except ERRORS as error:
        raise SystemExit(f"TV setup failed ({type(error).__name__}).") from None

    print("TV remote paired." if paired else "TV configured. Remote pairing pending.")
