"""Music through the Spotify app on this Mac: anything on Spotify, or a name of your own for a link in spotify.json."""

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal

from loguru import logger
from pydantic import Field

from .. import store
from ..agent.registry import Jarvis, Result
from ..providers.spotify import search
from ..settings import MUSIC_DIP
from ._cli import osa


def available() -> bool:
    """Whether the Spotify app is on this Mac."""
    return Path("/Applications/Spotify.app").exists()


async def tell(command: str) -> str:
    """One command to Spotify, in AppleScript. Telling it anything opens it."""
    return await osa(f'tell application "Spotify" to {command}')


async def running() -> bool:
    """Whether it's open. Asking doesn't open it."""
    return await osa('application "Spotify" is running') == "true"


class Spotify:
    """The music tool, which also turns the music down while Jarvis is awake."""

    def __init__(self) -> None:
        """Start with the music at its own volume."""
        self.changes: asyncio.Queue[bool] = asyncio.Queue()  # True as he wakes, False as he goes back to sleep
        self._normal: int | None = None  # the volume to go back to, while the music is dipped

    async def spotify(
        self,
        action: Literal["play", "pause", "next", "previous", "louder", "quieter"],
        name: str = "",
        steps: Annotated[int, Field(ge=1, le=5)] = 1,
    ) -> Result:
        """All music, never the TV's volume. play: name is any artist, song, album, playlist or mood in the user's
        words, e.g. "Blinding Lights The Weeknd" or "Thriller album". Without a name it resumes.
        steps: how many songs to skip ("skip two" is one call with 2), or how much louder or quieter."""
        if action != "play" and not await running():
            return Result("error", "Spotify isn't open.")

        if action == "play" and name:
            links = store.load("spotify.json", None if (store.STATE / "spotify.json").exists() else {})
            if links is None:
                return Result("error", "Can't read spotify.json. It may have a typo.")

            links = {key.lower(): link for key, link in links.items()}
            if name.lower() in links:
                kind, key = links[name.lower()].split("?")[0].split("/")[-2:]
                found = f"spotify:{kind}:{key}", name
            else:
                found = await search(name)

            if not found:
                return Result("error", f"Can't search without a Spotify key. Saved: {', '.join(links) or 'none'}.")

            uri, title = found
            await tell(f'play track "{uri}"')
            return Result("ok", f"Playing {title}.", standby="after_reply")

        if action in ("louder", "quieter"):
            volume = int(await tell("sound volume")) if self._normal is None else self._normal
            volume = max(0, min(100, volume + (15 if action == "louder" else -15) * steps))
            if self._normal is None:
                await tell(f"set sound volume to {volume}")
            else:
                self._normal = volume
        elif action in ("next", "previous"):
            for _ in range(steps):
                await tell(f"{action} track")
        else:
            await tell(action)

        return Result("ok", f"{action} done.", standby="after_reply" if action == "play" else None)

    async def follow(self) -> None:
        """One change at a time, in order. Stopped mid-dip, it brings the volume back first."""
        try:
            while True:
                await self._dip(await self.changes.get())
        finally:
            await self._dip(False)

    async def _dip(self, awake: bool) -> None:
        """Turn the music down as he wakes, and back up after."""
        with logger.catch(message="music  couldn't change the volume", level="WARNING"):
            if (not awake and self._normal is None) or not await running():
                return

            volume = int(await tell("sound volume"))
            if abs(volume - MUSIC_DIP) > 1:  # Spotify rounds. Further off, they changed it by hand: keep that
                self._normal = None

            if awake and self._normal is None and volume > MUSIC_DIP and await tell("player state") == "playing":
                self._normal = volume
                await tell(f"set sound volume to {MUSIC_DIP}")
            elif not awake and self._normal is not None:
                # A point more, because Spotify rounds down: otherwise it would end up quieter each time.
                await tell(f"set sound volume to {min(100, self._normal + 1)}")
                self._normal = None


def create(jarvis: Jarvis) -> Callable:
    """The tool, with the music dipping while Jarvis is awake."""
    spotify = Spotify()
    jarvis.on_wake.append(spotify.changes.put_nowait)
    jarvis.background(spotify.follow())
    return spotify.spotify
