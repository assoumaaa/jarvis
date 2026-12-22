"""The user's Ardia browser, through its own CLI: reading and using pages, and opening, switching or closing tabs."""

import shutil

from ..agent.deadline import TIMEOUT
from ..agent.registry import no_preamble
from ._cli import Args, output

CLI = "ardia"
# Page commands only. Left out: scripts and JavaScript (eval, script, repl, batch), cookies, storage, auth,
# downloads, uploads, network and DevTools, which could act outside the page or carry data off it.
COMMANDS = {
    "here", "open", "read", "snapshot", "links", "form", "query", "get", "is", "find", "text", "wait", "click",
    "dblclick", "fill", "type", "press", "hover", "focus", "check", "uncheck", "select", "scroll",
    "scrollintoview", "back", "forward", "reload", "close",
}  # fmt: skip


def available():
    return shutil.which(CLI) is not None


@no_preamble
def browser(args: Args):
    """Quick page lookups and explicit tab controls. Use T3 for food delivery, shopping and research.
    Ardia CLI arguments, without 'ardia'. Start a task on the user's page with ["browse","here"] for
    element refs, or ["browse","here","--read"] for its text, then e.g. ["browse","click","@e3"].
    ["browse","open",URL] loads a page in a background tab; read it with ["browse","wait","--text",WORDS]
    then ["browse","read","--max-chars","2000"]. Tabs: ["tabs","--flat"], ["tabs","activate",ID],
    ["tabs","open",URL,URL,...] (several links in one call), ["tabs","close",ID]. Append --help to any command for
    its syntax.
    Travel times and distances are on Google Maps: open
    https://www.google.com/maps/dir/?api=1&origin=…&destination=…&travelmode=driving (or walking), wait for " km"
    and read it. Start from the profile's home unless told otherwise, and say "from home" when you do.
    Never buy, pay, book, post, send or delete here: the user handles checkout personally.
    """
    if any(arg.lower().startswith(("file:", "javascript:", "data:")) for arg in args):
        return "Refused: web pages only."
    if args and args[0] in COMMANDS:  # the model sometimes leaves out "browse"
        args = ["browse", *args]
    match args:
        case ["browse", command, *_] if command in COMMANDS or command == "--help":
            return output([CLI, *args], timeout=TIMEOUT)
        case ["tabs", *rest] if not rest or rest[0] in ("--flat", "--json", "activate", "open", "close", "--help"):
            return output([CLI, *args])
    return f'Refused. Use ["browse", command, ...] with {", ".join(sorted(COMMANDS))}, or ["tabs", ...].'
