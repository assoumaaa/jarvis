"""One SwitchBot press toggles the AC. Its power state is unknowable from the Bot."""

import base64
import hmac
import json
import time
import uuid
from threading import Lock

import httpx

from ..agent.deadline import remaining
from ..agent.registry import Receipt, no_preamble
from ..settings import STATE

CONFIG = STATE / "switchbot"
PRESS = {"command": "press", "parameter": "default", "commandType": "command"}
_pressing = Lock()


def available():
    return all((CONFIG / name).is_file() for name in ("credentials.json", "bot"))


def _press():
    bot = (CONFIG / "bot").read_text().strip()
    keys = json.loads((CONFIG / "credentials.json").read_text())
    if not bot or not isinstance(keys, list) or not all(isinstance(key, str) and key for key in keys):
        raise ValueError("Incomplete SwitchBot configuration")

    token, secret = keys
    timestamp = str(time.time_ns() // 1_000_000)
    nonce = str(uuid.uuid4())
    digest = hmac.digest(secret.encode(), f"{token}{timestamp}{nonce}".encode(), "sha256")
    response = httpx.post(
        f"https://api.switch-bot.com/v1.1/devices/{bot}/commands",
        headers={"Authorization": token, "t": timestamp, "nonce": nonce, "sign": base64.b64encode(digest).decode()},
        json=PRESS,
        timeout=remaining(8),
    )
    response.raise_for_status()

    if response.json()["statusCode"] != 100:
        raise ValueError("SwitchBot did not accept the press")


@no_preamble
def switchbot() -> Receipt:
    """Press the AC (air conditioner) power button once for on, off or an explicit SwitchBot click.
    Both directions toggle the same button. Never retry or infer AC power state.
    """
    # An interrupted voice turn can leave its press running in a worker thread. Never queue a second toggle.
    if not _pressing.acquire(blocking=False):
        return Receipt("Skipped duplicate AC toggle.", "A click is already in progress.")

    try:
        _press()
        return Receipt("AC toggle sent once. Power state unknown.", "Click sent.")
    except (OSError, ValueError, KeyError, TypeError, httpx.HTTPError, httpx.InvalidURL):
        return Receipt("Click unconfirmed. Do not retry automatically.", "I couldn’t confirm the click.")
    finally:
        _pressing.release()
