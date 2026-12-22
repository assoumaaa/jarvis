"""Music through the Spotify app on this Mac. Your playlists go in spotify.json: {"Relax": "a copied Spotify link"}."""

import atexit
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Literal

from loguru import logger
from pydantic import Field

from .. import store
from ..agent.registry import Receipt, no_preamble
from ..settings import MUSIC_DIP
from ._cli import osa


def available():
    return Path("/Applications/Spotify.app").exists()


def tell(command):
    return osa(f'tell application "Spotify" to {command}')


def running():
    return osa('application "Spotify" is running') == "true"  # telling it anything would open it


def create(jarvis):
    normal = None  # the volume to go back to, while the music is dipped

    def dip(awake):
        nonlocal normal
        with logger.catch(message="music  couldn't change the volume", level="WARNING"):
            if (not awake and normal is None) or not running():
                return

            volume = int(tell("sound volume"))
            if abs(volume - MUSIC_DIP) > 1:  # Spotify rounds. Further off, they changed it by hand: keep that
                normal = None

            if awake and normal is None and volume > MUSIC_DIP and tell("player state") == "playing":
                normal = volume
                tell(f"set sound volume to {MUSIC_DIP}")
            elif not awake and normal is not None:
                tell(f"set sound volume to {min(100, normal + 1)}")  # it rounds down, a point quieter each time
                normal = None

    @no_preamble
    def spotify(
        action: Literal["play", "pause", "next", "previous", "louder", "quieter"],
        name: str = "",
        steps: Annotated[int, Field(ge=1, le=5)] = 1,
    ) -> str | Receipt:
        """All music, never the TV's volume. play: a saved playlist by name, or resume without one.
        steps: how many songs to skip ("skip two" is one call with 2), or how much louder or quieter."""
        nonlocal normal
        if action != "play" and not running():
            return "Spotify isn't open."

        if action == "play" and name:
            links = store.load("spotify.json", None if (store.STATE / "spotify.json").exists() else {})
            if links is None:
                return "Can't read spotify.json. It may have a typo."

            links = {key.lower(): link for key, link in links.items()}
            if name.lower() not in links:
                return f"Not saved. Saved: {', '.join(links) or 'none'}. Links go in spotify.json."

            kind, key = links[name.lower()].split("?")[0].split("/")[-2:]
            tell(f'play track "spotify:{kind}:{key}"')
        elif action in ("louder", "quieter"):
            volume = int(tell("sound volume")) if normal is None else normal
            volume = max(0, min(100, volume + (15 if action == "louder" else -15) * steps))
            if normal is None:
                tell(f"set sound volume to {volume}")
            else:
                normal = volume
        elif action in ("next", "previous"):
            for _ in range(steps):
                tell(f"{action} track")
        else:
            tell(action)

        spoken = f"{name}, coming up." if name else "Done."
        # Asleep, the volume comes back up now, not after he's done listening.
        return Receipt(f"{action} {name} sent.", spoken, then=jarvis.sleep if action == "play" else None)

    pool = ThreadPoolExecutor(1)  # in order, without holding up the microphone
    jarvis.on_wake.append(lambda awake: pool.submit(dip, awake))
    atexit.register(dip, False)  # stopped while the music is dipped
    return spotify
