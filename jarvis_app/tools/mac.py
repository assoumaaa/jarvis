"""The Mac: open apps, documents and links, run AppleScript and Shortcuts. Never a shell."""

import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse

from ..agent.registry import Jarvis, Result
from ..settings import TIMEOUT
from ._cli import Args, osa, output

# AppleScript that could run code, type, delete, move, send or reach secrets: a T3 job instead. Looked for in the
# whole script, because a click on "Empty Trash" is only words in quotes. « starts a raw event code, which can
# spell any of these.
BLOCKED = re.compile(
    r"«|do\s+shell\s+script|(run|load|store)\s+script|do\s+script|javascript|use\s+framework|"
    r"current\s+application's|\bdelete\b|\btrash\b|\berase\b|\bempty\b|\bsend\b|\bkeystroke\b|"
    r"key\s+code|password|keychain|\bduplicate\b|\bmove\b.*\bto\b|\bposix\b|open\s+for\s+access",
    re.IGNORECASE,
)
# Reading and writing files uses everyday words, so these count only as commands: outside quotes, comments and |names|.
FILES = re.compile(r"\b(read|write|alias|file)\b", re.IGNORECASE)
QUOTED = re.compile(r'"(?:\\.|[^"\\])*"|(?:--|#)[^\r\n]*|\(\*.*?\*\)|\|[^|\r\n]*\|', re.DOTALL)
DOCUMENTS = {".html", ".htm", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".md", ".txt", ".csv"}
APPS = [
    Path("/Applications"),
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
    Path.home() / "Applications",
]


async def warm_up() -> None:
    """System Events takes ~2.5 s to launch cold: start it before the first request."""
    try:
        await osa('tell application "System Events" to count processes')
    except (OSError, RuntimeError):
        pass


def find_app(name: str) -> Path | str:
    """The installed app for a spoken name ("T3 Code" -> T3 Code (Nightly).app), or a list to choose from."""
    apps = {p.stem: p for folder in APPS if folder.is_dir() for p in folder.glob("*.app")}
    key = name.strip().removesuffix(".app").lower()
    hits = [n for n in apps if n.lower() == key] or [n for n in apps if key in n.lower()]

    if len(hits) == 1:
        return apps[hits[0]]

    return "No unique app by that name. Installed: " + ", ".join(sorted(hits or apps))


async def open_target(target: str) -> Result:
    """An existing document or a web link, in whichever app the user opens those with."""
    if target.startswith(("/", "~", "file://")):
        path = Path(target.removeprefix("file://")).expanduser()
        if not path.is_file() or path.suffix.lower() not in DOCUMENTS:
            return Result("error", "Supported files only: existing HTML, PDF, image or text documents.")

        return await output(["open", str(path)])

    url = target if "://" in target else "https://" + target
    if urlparse(url).scheme not in ("http", "https"):
        return Result("error", "Only web links are supported.")

    return await output(["open", url])


async def mac(args: Args) -> Result:
    """A Mac command as arguments: ["open","-a","Notes"], ["open","https://example.org"],
    ["osascript","-e","set volume output volume 50"], ["shortcuts","list"] or ["shortcuts","run","Name"].
    Move a window with its Window menu, e.g. ["osascript","-e",'tell application "System Events" to tell process
    "Spotify" to click menu item "Left" of menu 1 of menu item "Move & Resize" of menu "Window" of menu bar 1'].
    Fill and Center are directly in the Window menu. Bring the app to the front first with open -a.
    No shell, frameworks, files or keystrokes. Append --help to shortcuts for its syntax.
    Run only a shortcut whose name says it does what was asked; if none does, say so.
    Never buy, pay, book, post, send or delete this way: that's a T3 job, and it asks the user first."""
    match args:
        case ["open", "-a", name] if name.strip():
            app = find_app(name)
            return await output(["open", "-a", str(app)]) if isinstance(app, Path) else Result("needs_input", app)
        case ["open", target] if target.strip() and not target.startswith("-"):
            return await open_target(target.strip())
        case ["osascript", "-e", script] if script.strip():
            if BLOCKED.search(script) or FILES.search(QUOTED.sub(" ", script)):
                return Result(
                    "error",
                    "Refused: that could run commands, change files or send something. Offer a T3 task instead.",
                )

            return Result("ok", (await osa(script))[:300] or "Script completed.")
        case ["shortcuts", "list" | "run" | "view" | "--help", *rest] if all(
            a == "--help" or a[:1] != "-" for a in rest
        ):
            return await output(args, timeout=TIMEOUT)

    return Result("error", "Refused. Use open, osascript -e or shortcuts list, run or view.")


def create(jarvis: Jarvis) -> Callable:
    """The tool, with System Events starting up."""
    jarvis.background(warm_up())
    return mac
