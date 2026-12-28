"""One SwitchBot press toggles the AC. Its power state is unknowable from the Bot."""

import asyncio
import base64
import functools
import hmac
import time
import uuid
from collections.abc import Callable

import httpx

from ..agent.registry import Jarvis, Result
from ..settings import secret


@functools.cache
def keys() -> list[str | None]:
    """The Bot's device ID, the token and the secret, from the Keychain."""
    return [secret(f"jarvis-switchbot-{name}") for name in ("bot", "token", "secret")]


def available() -> bool:
    """Whether all three keys are there."""
    return all(keys())


class PowerButton:
    """The AC's power button, pressed through SwitchBot's cloud.

    The same button turns the AC on and off, so a second press undoes the first. That's why only one press can be
    under way at a time, and why one that has started always finishes, even when the user talks over Jarvis.
    """

    def __init__(self, jarvis: Jarvis) -> None:
        """Start with no press under way.

        Args:
            jarvis: Sees to it that a press finishes, even as he stops.
        """
        self._jarvis = jarvis
        self._press_task: asyncio.Task[Result] | None = None

    async def switchbot(self) -> Result:
        """Press the AC (air conditioner) power button once for on, off or an explicit SwitchBot click.
        Both directions toggle the same button. Once pressed, the AC is as they asked. Never retry.
        """
        if self._press_task and not self._press_task.done():
            return Result("error", "Skipped duplicate AC toggle. A click is already in progress.")

        # Talking over Jarvis cancels this call. The shield keeps that from reaching the press, which may be sent.
        self._press_task = self._jarvis.must_finish(self._press())
        return await asyncio.shield(self._press_task)

    async def _press(self) -> Result:
        """Press the button once.

        Once the request is sent, we assume the press goes through. Waiting for proof gains nothing: the Bot can't
        say whether the AC is on, and pressing again to be sure would undo the first press.

        Returns:
            ``ok`` once the press is sent, even if SwitchBot never answers. ``error`` if it couldn't be sent, or
            SwitchBot refused it.
        """
        bot, token, key = keys()
        timestamp = str(time.time_ns() // 1_000_000)
        nonce = str(uuid.uuid4())
        digest = hmac.digest(key.encode(), f"{token}{timestamp}{nonce}".encode(), "sha256")
        try:
            async with httpx.AsyncClient(timeout=8) as client:
                response = await client.post(
                    f"https://api.switch-bot.com/v1.1/devices/{bot}/commands",
                    headers={
                        "Authorization": token,
                        "t": timestamp,
                        "nonce": nonce,
                        "sign": base64.b64encode(digest).decode(),
                    },
                    # How SwitchBot's API spells a single press.
                    json={"command": "press", "parameter": "default", "commandType": "command"},
                )

            response.raise_for_status()
            if response.json()["statusCode"] != 100:
                raise ValueError("SwitchBot did not accept the press")
        except httpx.ReadTimeout:
            # The request went out and only the answer is missing, so the press counts as done. A connection that
            # never opened raises ConnectTimeout or ConnectError instead, and fails below.
            pass
        except (OSError, ValueError, KeyError, TypeError, httpx.HTTPError, httpx.InvalidURL):
            return Result("error", "SwitchBot didn't take the press. Do not retry automatically.")

        return Result("ok", "AC button pressed.")


def create(jarvis: Jarvis) -> Callable:
    """The tool, for the one button there is."""
    return PowerButton(jarvis).switchbot
