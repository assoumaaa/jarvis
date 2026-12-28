"""Running commands for the tools: an argument list, never a shell, with no inherited input."""

import asyncio
import os
from pathlib import Path
from subprocess import PIPE, CompletedProcess
from typing import Annotated

from pydantic import Field

from ..agent.registry import Result

Args = Annotated[list[str], Field(min_length=1, max_length=32)]
LIMIT = 3000


def environment() -> dict[str, str]:
    """Without the rest, which can hold keys."""
    return {k: os.environ[k] for k in ("HOME", "USER", "PATH", "TMPDIR", "LANG", "LOGNAME") if k in os.environ}


async def run(
    cmd: list[str], *, input: str = "", cwd: Path | None = None, timeout: float = 15
) -> CompletedProcess[str]:
    """Run a command to its end. It's killed if that takes too long or the user talks over Jarvis."""
    process = await asyncio.create_subprocess_exec(
        *cmd, stdin=PIPE, stdout=PIPE, stderr=PIPE, env=environment(), cwd=cwd
    )
    try:
        async with asyncio.timeout(timeout):
            out, err = await process.communicate(input.encode())
    finally:
        if process.returncode is None:
            process.kill()

    return CompletedProcess(cmd, process.returncode, out.decode(), err.decode())


def clip(text: str) -> str:
    """Cut to what the model can use."""
    return text if len(text) <= LIMIT else text[:LIMIT] + " …(cut)"


async def output(cmd: list[str], *, timeout: float = 15) -> Result:
    """Run a command and give the model what it printed."""
    result = await run(cmd, timeout=timeout)
    if result.returncode:
        return Result("error", clip("Command failed. " + (result.stderr or result.stdout).strip()))

    return Result("ok", clip(result.stdout.strip() or "Command completed."))


async def osa(script: str) -> str:
    """Run AppleScript. Raises PermissionError if macOS hasn't allowed it, or RuntimeError with what went wrong."""
    out = await run(["osascript", "-l", "AppleScript", "-"], input=script)
    if out.returncode:
        error = out.stderr.strip()[-300:]
        if any(code in error for code in ("-25211", "-1743", "assistive access", "not allowed")):
            raise PermissionError(
                "Allow Jarvis in System Settings > Privacy & Security > Accessibility and Automation."
            )

        raise RuntimeError(error)

    return out.stdout.strip()
