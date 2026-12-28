"""The pipe to the menu bar app (macos/main.swift): lines for it on stdout, and one from it for each press of
the talk button. In a terminal, the presses are the Enter key."""

import sys
from collections.abc import Iterator


def state(mode: str) -> None:
    """What he's doing now, for the icon."""
    print("STATE", mode, flush=True)


def heard() -> None:
    """The microphone works: without this for 40 seconds, the app restarts Jarvis."""
    print("HEARD", flush=True)


def display(link: str | None) -> None:
    """The status page's address, or that it has none."""
    print("DISPLAY", link or "offline", flush=True)


def presses() -> Iterator[str]:
    """One line for each press, until the app goes away."""
    yield from sys.stdin
