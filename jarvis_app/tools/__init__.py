"""One file per tool, holding a function with the file's name. Its type hints and docstring are all the model sees.

Every tool returns a Result with facts for the model. The voice pipeline handles replies and standby.
A file can also have:
    create(jarvis)  builds that function instead, for a tool that keeps something running or speaks up later.
                    It can call jarvis.announce("Exact words."), jarvis.announce(report, report=True), for the
                    model to sum up. A function added to jarvis.on_wake is called with True
                    as he wakes and False as he goes back to sleep: it must return at once.
    available()     False leaves the tool out, when what it needs isn't on this Mac.
Files whose names start with an underscore are shared helpers.
"""

from importlib import import_module
from pkgutil import iter_modules

from loguru import logger


def load(jarvis):
    functions = []
    for name in sorted(file.name for file in iter_modules(__path__) if not file.name.startswith("_")):
        module = import_module(f".{name}", __name__)
        if hasattr(module, "available") and not module.available():
            logger.info(f"tool   {name} isn't set up on this Mac")
            continue

        functions.append(module.create(jarvis) if hasattr(module, "create") else getattr(module, name))

    return functions
