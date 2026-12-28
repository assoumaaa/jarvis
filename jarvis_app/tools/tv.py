"""The Samsung TV on the home network."""

from typing import Annotated, Any, Literal

from pydantic import Field

from .. import store
from ..agent.registry import Result
from ..providers import samsung

Action = Literal["on", "off", "volume", "volume_up", "volume_down", "set_volume", "mute", "unmute", "pair"]
Level = Annotated[int, Field(ge=0, le=100)]


def available() -> bool:
    """Whether a TV has been set up with providers/samsung.py."""
    return bool(store.load(samsung.FILE, {}).get("id"))


async def tv(action: Action, level: Level | None = None) -> Result:
    """Samsung TV power and sound. Use for the TV, television or Samsung, including follow-ups about its sound.
    on/off are TV power. mute/unmute affect TV sound. volume reads it. set_volume needs the requested level 0-100.
    volume_up/down change by level steps (default 1). Never guess an absolute level. Never retry a command.
    Only use pair when explicitly asked to pair the TV. It shows a prompt on screen.
    """
    try:
        return await _run(store.load(samsung.FILE, {}), action, level)
    except samsung.ERRORS:
        return Result("error", "The TV didn't respond.")


async def _run(config: dict[str, Any], action: Action, level: int | None) -> Result:
    if action == "set_volume" and level is None:
        return Result("needs_input", "TV volume level missing.")

    if level is not None and action not in ("set_volume", "volume_up", "volume_down"):
        return Result("error", "Volume level does not apply. Command skipped.")

    if action == "on":  # nothing answers a wake signal, so once it's sent we assume the TV turns on
        samsung.wake(config["mac"])
        return Result("ok", "The TV is on.")

    state = await samsung.locate(config)
    if state != "on":
        if state in ("off", "standby"):
            return Result("data", "The TV is off.")
        return Result("error", "TV unreachable.")

    if action == "pair":
        await samsung.pair_remote(config)
        return Result("ok", "TV remote paired.")

    if action == "off":
        if not config.get("token"):
            return Result("needs_input", "TV pairing required first. Choose Allow on the TV when pairing.")

        await samsung.power_off(config)
        return Result("ok", "The TV is off.")

    ip = config["ip"]
    if action in ("mute", "unmute"):
        await samsung.sound(ip, "Mute", action == "mute")
        return Result("ok", "TV muted." if action == "mute" else "TV unmuted.")

    if action == "volume":
        current = await samsung.sound(ip, "Volume")
        muted = await samsung.sound(ip, "Mute")
        return Result("data", f"TV volume is {current}" + (", muted." if muted else "."))

    if action in ("volume_up", "volume_down"):
        current = await samsung.sound(ip, "Volume")
        steps = 1 if level is None else level
        level = max(0, min(100, current + (steps if action == "volume_up" else -steps)))

        if current == level:
            return Result("ok", f"TV volume is already {level}.")
    elif action != "set_volume":
        raise ValueError("Unknown TV action")

    await samsung.sound(ip, "Volume", level)
    return Result("ok", f"TV volume set to {level}.")
