"""What's the user's own, as JSON they edit in Jarvis's folder: their profile and their lamps."""

import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .settings import CONFIG, STATE
from .store import load

FILE = STATE / "profile.json"
TEMPLATE = CONFIG / "profile.example.json"


class Profile(BaseModel):
    """Facts about the user that every request carries to the model."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = ""
    city: str = ""
    about: str = ""
    places: dict[str, str] = Field(default_factory=dict)  # "home": an address, for directions
    words: list[str] = Field(
        default_factory=list
    )  # names speech recognition misspells: the model knows to look for them


def create() -> Path:
    """The profile file, created from the example (readable only by you) if it doesn't exist."""
    FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(FILE, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as out:
            out.write(TEMPLATE.read_text())
    except FileExistsError:
        pass

    return FILE


def read() -> Profile | None:
    """The profile, an empty one if there's no file, or None if it doesn't parse."""
    try:
        return Profile.model_validate_json(FILE.read_text())
    except FileNotFoundError:
        return Profile()
    except (OSError, ValueError):
        return None


def lamps() -> list[dict[str, Any]]:
    """The Govee lamps listed in lamps.json, in the format of config/lamps.example.json."""
    return load("lamps.json", [])
