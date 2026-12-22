"""The Samsung TV on the home network."""

from threading import Lock
from typing import Annotated, Literal

from pydantic import Field

from .. import store
from ..agent.registry import Receipt, no_preamble
from ..providers import samsung

Action = Literal["on", "off", "volume", "volume_up", "volume_down", "set_volume", "mute", "unmute", "pair"]
Level = Annotated[int, Field(ge=0, le=100)]
_lock = Lock()


def available():
    return bool(store.load(samsung.FILE, {}).get("id"))


@no_preamble
def tv(action: Action, level: Level | None = None) -> Receipt:
    """Samsung TV power and sound. Use for the TV, television or Samsung, including follow-ups about its sound.
    on/off are TV power. mute/unmute affect TV sound. volume reads it. set_volume needs the requested level 0-100.
    volume_up/down change by level steps (default 1). Never guess an absolute level. Never retry a command.
    Only use pair when explicitly asked to pair the TV. It shows a prompt on screen.
    """
    if not _lock.acquire(blocking=False):
        return Receipt("TV busy. Command skipped.", "A TV command is already in progress.")

    try:
        text = _run(store.load(samsung.FILE, {}), action, level)
    except samsung.ERRORS:
        text = "I couldn't confirm that with the TV."
    finally:
        _lock.release()

    return Receipt(text, text)


def _run(config, action, level):
    if action == "set_volume" and level is None:
        return "What TV volume should I set?"

    if level is not None and action not in ("set_volume", "volume_up", "volume_down"):
        return "I didn't send that TV command. The volume level doesn't apply."

    if action == "on":
        samsung.wake(config["mac"])
        return "TV wake signal sent."

    state = samsung.locate(config)
    if state != "on":
        return "The TV is off." if state in ("off", "standby") else "I can't reach the TV."

    if action == "pair":
        samsung.pair_remote(config)
        return "TV remote paired."

    if action == "off":
        if not config.get("token"):
            return "Say pair my TV first, then choose Allow on the TV."

        samsung.power_off(config)
        return "TV power-off command sent."

    ip = config["ip"]
    if action in ("mute", "unmute"):
        samsung.sound(ip, "Mute", action == "mute")
        return "TV muted." if action == "mute" else "TV unmuted."

    if action == "volume":
        current = samsung.sound(ip, "Volume")
        muted = samsung.sound(ip, "Mute")
        return f"TV volume is {current}" + (", muted." if muted else ".")

    if action in ("volume_up", "volume_down"):
        current = samsung.sound(ip, "Volume")
        steps = 1 if level is None else level
        level = max(0, min(100, current + (steps if action == "volume_up" else -steps)))

        if current == level:
            return f"TV volume is already {level}."
    elif action != "set_volume":
        raise ValueError("Unknown TV action")

    samsung.sound(ip, "Volume", level)
    return f"TV volume set to {level}."
