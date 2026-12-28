"""One file per tool, holding a function with the file's name. Its type hints and docstring are all the model sees.

Every tool returns a Result with facts for the model. The voice pipeline handles replies and standby.
Everything shares one event loop with the microphone, so a tool that waits for anything (the network, another
command) is an async function. Talking over Jarvis cancels it where it waits, and nothing after that runs, except
what it handed to jarvis.must_finish.
A file can also have:
    create(jarvis)  builds that function instead, for a tool that remembers something between calls, keeps
                    something running or speaks up later.
                    What it can ask of him is in agent/registry.py: announce, background,
                    must_finish and on_wake.
    available()     False leaves the tool out, when what it needs isn't on this Mac.
Files whose names start with an underscore are shared helpers.
"""

from collections.abc import Callable
from importlib import import_module
from pkgutil import iter_modules

from loguru import logger

from ..agent.registry import Jarvis


def load(jarvis: Jarvis) -> list[Callable]:
    """Every tool this Mac has what it takes for."""
    functions = []
    for name in sorted(file.name for file in iter_modules(__path__) if not file.name.startswith("_")):
        module = import_module(f".{name}", __name__)
        if hasattr(module, "available") and not module.available():
            logger.info(f"tool   {name} isn't set up on this Mac")
            continue

        functions.append(module.create(jarvis) if hasattr(module, "create") else getattr(module, name))

    return functions
