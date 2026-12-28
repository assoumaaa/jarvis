"""Small JSON files in Jarvis's own folder, so that a restart loses nothing."""

import json
from typing import Any

from loguru import logger

from .settings import STATE


def load(name: str, default: Any) -> Any:
    """What was saved under this name, or the default if there's none or it can't be read."""
    try:
        return json.loads((STATE / name).read_text())
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as error:
        logger.warning(f"store  can't read {name}: {error}")
        return default


def save(name: str, data: Any) -> bool:
    """Save it, readable only by the user, and say whether that worked."""
    try:  # written aside and swapped in, so stopping halfway can't leave half a file
        draft = STATE / f"{name}.new"
        draft.touch(mode=0o600)
        draft.write_text(json.dumps(data, indent=2))
        draft.replace(STATE / name)
        return True
    except OSError as error:
        logger.warning(f"store  can't save {name}: {error}")
        return False
