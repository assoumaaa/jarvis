"""Usage: ./jarvis [listen] | ./jarvis profile"""

import asyncio
import fcntl
import subprocess
import sys

from .settings import STATE


def main() -> None:
    """Open the profile, or run Jarvis if he isn't already running."""
    command = (sys.argv[1:] or ["listen"])[0]
    if command == "profile":
        from . import profile

        subprocess.run(["open", "-e", profile.create()], check=True)
    elif command == "listen":
        from .app import listen

        STATE.mkdir(parents=True, exist_ok=True)
        with (STATE / "voice.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                sys.exit("Jarvis is already running.")

            if sys.stdin.isatty():
                print("Say “Hey Jarvis”, or press Enter to talk. Control-C stops him.")

            asyncio.run(listen())
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print()
