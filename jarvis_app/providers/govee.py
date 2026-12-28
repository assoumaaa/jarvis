"""Govee lamps: over the LAN when they answer a scan, otherwise through Govee's cloud API."""

import functools
import json
import socket
import threading
import time

import httpx

from ..agent.deadline import remaining
from ..settings import secret

CLOUD = "https://openapi.api.govee.com/router/api/v1/device/control"
RESCAN = 300  # seconds
_lan, _scanned = {}, None
_lock = threading.Lock()


def scan(wait=1.5):
    """LAN-enabled lamps: device id -> IP. Needs Local Network access for the app running Jarvis."""
    found = {}
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listen,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out,
    ):
        listen.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listen.bind(("", 4002))
        listen.settimeout(0.3)
        end = time.monotonic() + wait

        while time.monotonic() < end:
            out.sendto(b'{"msg":{"cmd":"scan","data":{"account_topic":"reserve"}}}', ("239.255.255.250", 4001))
            try:
                data, addr = listen.recvfrom(4096)
                found[json.loads(data)["msg"]["data"]["device"]] = addr[0]
            except (TimeoutError, ValueError, KeyError, TypeError):
                pass

    return found


def refresh():
    global _lan
    try:
        _lan = scan()
    except OSError:
        _lan = {}


def addresses():
    """The LAN lamps as last seen. A scan takes over two seconds, so an old one is renewed in the background."""
    global _scanned
    with _lock:
        if _scanned is None or time.monotonic() - _scanned >= RESCAN:
            _scanned = time.monotonic()
            threading.Thread(target=refresh, daemon=True, name="lamp scan").start()

    return _lan


@functools.cache
def cloud():
    """One connection, kept open: setting up a new one takes most of a second."""
    return httpx.Client(
        timeout=10,
        limits=httpx.Limits(keepalive_expiry=300),
        headers={"Govee-API-Key": secret("jarvis-govee-api-key") or ""},
    )


def change(lamp, power="", brightness=0, rgb=None, kelvin=0):
    """Change one lamp. Returns what happened, for the model to report."""
    if power == "off":
        brightness, rgb, kelvin = 0, None, 0

    if kelvin:
        low, high = lamp["kelvin"]
        kelvin = max(low, min(high, kelvin))

    ip = addresses().get(lamp["device"])
    if ip:
        over_lan(ip, power, brightness, rgb, kelvin)
        return "sent", f"{lamp['name']}: sent over the network (no confirmation from the lamp)."

    status, detail = through_cloud(lamp, power, brightness, rgb, kelvin)
    return status, f"{lamp['name']}: {detail}"


def over_lan(ip, power, brightness, rgb, kelvin):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:

        def send(cmd, **data):
            remaining()
            sock.sendto(json.dumps({"msg": {"cmd": cmd, "data": data}}).encode(), (ip, 4003))

        if power:
            send("turn", value=int(power == "on"))

        if rgb or kelvin:
            r, g, b = rgb or (0, 0, 0)
            send("colorwc", color={"r": r, "g": g, "b": b}, colorTemInKelvin=kelvin)

        if brightness:
            send("brightness", value=brightness)


def through_cloud(lamp, power, brightness, rgb, kelvin):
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
            response = cloud().post(CLOUD, json={"requestId": "jarvis", "payload": payload}, timeout=remaining(10))
            if response.json().get("code") != 200:
                return "error", f"Govee refused the {instance} change."
        except (httpx.HTTPError, ValueError) as error:
            return "unknown", f"Govee's cloud failed ({type(error).__name__})."

    return "ok", "done, through Govee's cloud."
