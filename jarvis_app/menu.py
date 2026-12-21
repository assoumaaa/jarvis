"""The pipe to the menu bar app (macos/main.swift): lines for it on stdout, and one from it for each press of
the talk button. In a terminal, the presses are the Enter key."""

import sys


def state(mode):
    print("STATE", mode, flush=True)


def heard():
    """The microphone works: without this for 40 seconds, the app restarts Jarvis."""
    print("HEARD", flush=True)


def display(link):
    print("DISPLAY", link or "offline", flush=True)


def presses():
    yield from sys.stdin
