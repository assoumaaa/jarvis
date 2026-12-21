"""Timers. Jarvis watches the clock himself and says when one is done, even from standby or after a restart."""

import threading
import time
from typing import Annotated, Literal

from pydantic import Field

from ..store import load, save

SAVED = "timers.json"


def span(seconds):
    """90 → "90-second", 600 → "10-minute", 7200 → "2-hour": how a timer is called when it has no label."""
    for size, unit in ((3600, "hour"), (60, "minute"), (1, "second")):
        if seconds % size == 0:
            return f"{seconds // size}-{unit}"


def length(seconds):
    minutes, seconds = divmod(round(seconds), 60)
    return f"{minutes} min {seconds} s" if minutes else f"{seconds} s"


class Timers:
    def __init__(self, ring):
        self.ring = ring  # called with what to say
        self.ends = load(SAVED, {})  # name → when it ends, in clock time: it survives a restart and the Mac's sleep
        self.lock = threading.Lock()

    def timer(
        self,
        action: Literal["set", "cancel", "list"],
        seconds: Annotated[int, Field(ge=0, le=86400)] = 0,
        label: str = "",
    ):
        """Countdown timers. set: start one for seconds, with a label like "pasta" if the user gave one.
        cancel: stop the one with that label, or all of them when label is empty. list: what's left on each."""
        name = label.strip().lower().removesuffix("timer").strip()
        with self.lock:
            if action == "set":
                if not seconds:
                    return "Ask how long the timer should be."
                name = name or span(seconds)
                self.ends[name] = time.time() + seconds
                save(SAVED, self.ends)
                return f"{name} timer set."
            if action == "cancel":
                stopped = [n for n in ([name] if name else list(self.ends)) if self.ends.pop(n, None)]
                save(SAVED, self.ends)
                return f"Cancelled: {', '.join(stopped)}." if stopped else "No such timer running."
            now = time.time()
            return " ".join(f"{n}: {length(max(0, end - now))} left." for n, end in self.ends.items()) or "No timers."

    def check(self):
        """Ring the ones that are done."""
        now = time.time()
        with self.lock:
            done = {name: end for name, end in self.ends.items() if end <= now}
            if done:
                self.ends = {name: end for name, end in self.ends.items() if name not in done}
                save(SAVED, self.ends)
        for name, end in done.items():
            late = now - end  # he was off, or the Mac was asleep
            self.ring(f"Sir, your {name} timer " + (f"finished {length(late)} ago." if late > 30 else "is done."))

    def watch(self):
        while True:
            self.check()
            time.sleep(0.25)


def create(jarvis):
    timers = Timers(jarvis.announce)
    threading.Thread(target=timers.watch, daemon=True, name="timers").start()
    return timers.timer
