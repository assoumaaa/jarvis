"""The user's Govee lamps, by short name ("desk" for "Desk Lamp") or all together."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import Annotated, Literal

from pydantic import Field

from .. import profile
from ..agent.registry import Result
from ..providers import govee

Channel = Annotated[int, Field(ge=0, le=255)]
RGB = Annotated[list[Channel], Field(min_length=3, max_length=3, description="Red, green, blue channels in order.")]


def available():
    return bool(profile.lamps())


def create(jarvis):
    lamps = {lamp["name"].lower().removesuffix(" lamp"): lamp for lamp in profile.lamps()}
    aliases = "; ".join(f"{name}: {', '.join(lamp['aliases'])}" for name, lamp in lamps.items() if lamp.get("aliases"))
    govee.addresses()  # look for them on the network now, before the first request

    def lamp(
        lamp: Annotated[Literal[*lamps, "all"], Field(description="Also known as " + aliases if aliases else None)],
        power: Literal["on", "off"] = "",
        brightness: Annotated[int, Field(ge=1, le=100)] = 0,
        rgb: RGB = None,
        kelvin: Annotated[int, Field(gt=0)] = 0,
    ) -> Result:
        """Adjust Govee lights. Combine changes in one call per lamp or use all for the group.
        "Lights off" without a name and "good night" both mean power off for all lamps.
        For colours choose any RGB triple, e.g. [138, 43, 226] for purple. For white use kelvin
        instead (warm 2700, neutral 4000, cool 6000). Each lamp limits its own temperature.
        """
        if rgb and kelvin:
            return Result("error", "Choose either RGB or a white temperature.")

        if not (power or brightness or rgb or kelvin):
            return Result("needs_input", "Say what to change: power, brightness, colour or white temperature.")

        chosen = list(lamps.values()) if lamp == "all" else [lamps[lamp]]
        with ThreadPoolExecutor(len(chosen)) as pool:
            jobs = [
                pool.submit(copy_context().run, govee.change, one, power, brightness, rgb, kelvin) for one in chosen
            ]
            results = [job.result() for job in jobs]

        statuses = {status for status, _ in results}
        if statuses <= {"ok", "sent"}:
            status = "sent" if "sent" in statuses else "ok"
        else:
            status = statuses.pop() if len(statuses) == 1 else "partial"

        return Result(status, "; ".join(detail for _, detail in results))

    return lamp
