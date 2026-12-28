"""Timers, which Jarvis counts down himself, even from standby or after a restart. Reminders, which ring your iPhone.

Reminders live in Apple Reminders, so they can be seen and changed on the phone. The README has the shortcut they need.
"""

import asyncio
import json
import time
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field

from .. import store
from ..agent.registry import Jarvis, Result
from ._cli import clip, osa, run

SAVED = "timers.json"
COMING = "every reminder whose completed is false and due date > (current date)"  # AppleScript
LIST = f"""tell application "Reminders" to set {{titles, dues}} to {{name, due date}} of ({COMING})
set found to ""
repeat with i from 1 to count of titles
    set found to found & item i of titles & " — " & (item i of dues as string) & linefeed
end repeat
return found"""


def span(seconds: int) -> str:
    """90 → "90-second", 600 → "10-minute", 7200 → "2-hour": how a timer is called when it has no label."""
    for size, unit in ((3600, "hour"), (60, "minute")):
        if seconds % size == 0:
            return f"{seconds // size}-{unit}"

    return f"{seconds}-second"


def length(seconds: float) -> str:
    """90 → "1 min 30 s": how long is left, or how late it is."""
    minutes, seconds = divmod(round(seconds), 60)
    return f"{minutes} min {seconds} s" if minutes else f"{seconds} s"


async def remind(label: str, at: str) -> Result:
    """Set one that rings the phone, through the user's shortcut."""
    try:
        when = datetime.fromisoformat(at).astimezone()  # local, unless it says otherwise
    except ValueError:
        return Result("error", "Give the time like 2026-01-31T09:00.")

    if when <= datetime.now().astimezone():
        return Result("needs_input", "That time has passed. Ask which time they mean.")

    # A file, because macOS asks for permission about piped input.
    wanted = {"title": label or f"{when:%H:%M} alarm", "at": f"{when:%Y-%m-%d %H:%M}"}
    if not store.save("reminder.json", wanted):
        return Result("error", "Not set: it couldn't be saved.")

    done = await run(
        ["shortcuts", "run", "Jarvis Alarm", "--input-path", str(store.STATE / "reminder.json")], timeout=10
    )
    if done.returncode:
        return Result("error", f"Not set. {done.stderr.strip()[-300:]}")

    return Result("ok", f"Set for {when:%A %d %B, %H:%M}, once. The phone will ring.")


async def forget(label: str) -> Result:
    """Cancel a reminder. Only one that listing shows, and never several at once."""
    if not label:
        return Result("needs_input", "Ask which one.")

    named = f"{COMING} and name is {json.dumps(label, ensure_ascii=False)}"
    script = f"set found to ({named})\nif (count of found) is 1 then delete (item 1 of found)\nreturn count of found"
    found = await osa(f'tell application "Reminders"\n{script}\nend tell')

    if found == "1":
        return Result("ok", f"Cancelled the {label} reminder.")

    if found == "0":
        return Result("error", "None by that name. List them to check.")

    return Result("error", f"Nothing cancelled: {found} reminders have that name. They can pick one on the phone.")


async def reminders() -> str:
    """Those still to come, or why they can't be read."""
    try:
        return clip(await osa(LIST)) or "none."
    except (OSError, RuntimeError) as error:  # the timers still get listed
        return f"can't be read. {error}"


class Timers:
    """The countdowns, saved as they change so that a restart loses none."""

    def __init__(self, ring: Callable[[str], None]) -> None:
        """Pick up the ones still running from last time.

        Args:
            ring: Called with what to say when one is done.
        """
        self.ring = ring
        # name → when it ends, in clock time: it survives a restart and the Mac's sleep
        self.ends: dict[str, float] = store.load(SAVED, {})

    async def timer(
        self,
        action: Literal["set", "cancel", "cancel_reminder", "list"],
        seconds: Annotated[int, Field(ge=0, le=86400)] = 0,
        label: str = "",
        at: Annotated[str, Field(description="Only a time of day they said. Without one, ask for it first")] = "",
    ) -> Result:
        """Timers, alarms and reminders. set: a countdown of seconds, with a label like "pasta" if the user gave one.
        Or an alarm or reminder that rings their phone: at is the local time, like 2026-01-31T09:00, and label what
        it's for, like "Call the bank". It can't repeat: they can turn that on in the phone's Reminders.
        cancel: the countdown with that label, or every one when label is empty. cancel_reminder: the alarm or
        reminder with exactly that label. list: all of them."""
        if action == "set" and at:
            return await remind(label.strip(), at)

        if action == "cancel_reminder":
            return await forget(label.strip())

        name = label.strip().lower().removesuffix("timer").strip()
        if action == "set":
            if not seconds:
                return Result("needs_input", "Not set. Ask when, or for how long.")

            name = name or span(seconds)
            self.ends[name] = time.time() + seconds
            store.save(SAVED, self.ends)
            return Result("ok", f"{name} timer set.")

        if action == "cancel":
            stopped = [n for n in ([name] if name else list(self.ends)) if self.ends.pop(n, None)]
            store.save(SAVED, self.ends)
            return (
                Result("ok", f"Cancelled timers: {', '.join(stopped)}.")
                if stopped
                else Result("error", "No such timer is running.")
            )

        now = time.time()
        left = " ".join(f"{n}: {length(max(0, end - now))} left." for n, end in self.ends.items())
        return Result("data", f"Timers: {left or 'none.'} Reminders: {await reminders()}")

    def check(self) -> None:
        """Ring the ones that are done."""
        now = time.time()
        done = {name: end for name, end in self.ends.items() if end <= now}
        if done:
            self.ends = {name: end for name, end in self.ends.items() if name not in done}
            store.save(SAVED, self.ends)

        for name, end in done.items():
            late = now - end  # he was off, or the Mac was asleep
            self.ring(f"Sir, your {name} timer " + (f"finished {length(late)} ago." if late > 30 else "is done."))

    async def watch(self) -> None:
        """Ring each one as it ends, for as long as Jarvis runs."""
        while True:
            self.check()
            await asyncio.sleep(0.25)


def create(jarvis: Jarvis) -> Callable:
    """The tool, with its countdowns running."""
    timers = Timers(jarvis.announce)
    jarvis.background(timers.watch())
    return timers.timer
