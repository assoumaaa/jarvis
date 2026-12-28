"""Running commands for the tools: an argument list, never a shell, with no inherited input."""

import os
import subprocess
from typing import Annotated

from pydantic import Field

from ..agent.deadline import remaining
from ..agent.registry import Result

Args = Annotated[list[str], Field(min_length=1, max_length=32)]
LIMIT = 3000


def environment():
    """Without the rest, which can hold keys."""
    return {k: os.environ[k] for k in ("HOME", "USER", "PATH", "TMPDIR", "LANG", "LOGNAME") if k in os.environ}


def run(cmd, *, input="", cwd=None, timeout=15):
    return subprocess.run(
        cmd,
        input=input,
        env=environment(),
        cwd=cwd,
        timeout=remaining(timeout),
        check=False,
        capture_output=True,
        text=True,
    )


def clip(text):
    return text if len(text) <= LIMIT else text[:LIMIT] + " …(cut)"


def output(cmd, **kwargs):
    result = run(cmd, **kwargs)
    if result.returncode:
        return Result("error", clip("Command failed. " + (result.stderr or result.stdout).strip()))

    return Result("ok", clip(result.stdout.strip() or "Command completed."))


def osa(script):
    out = run(["osascript", "-l", "AppleScript", "-"], input=script)
    if out.returncode:
        error = out.stderr.strip()[-300:]
        if any(code in error for code in ("-25211", "-1743", "assistive access", "not allowed")):
            raise PermissionError(
                "Allow Jarvis in System Settings > Privacy & Security > Accessibility and Automation."
            )

        raise RuntimeError(error)

    return out.stdout.strip()
