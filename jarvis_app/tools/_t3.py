"""T3's local thread CLI and the two operations it lacks: project discovery and stop."""

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from websockets.asyncio.client import connect

from ..settings import ROOT
from ._cli import run

HOME = Path.home() / ".t3"


async def cli(*args: str, message: str = "") -> dict[str, Any]:
    """Run one `t3 thread` command, with any message on its input."""
    out = await run(["t3", "thread", *args, "--json", *(["-"] if message else [])], input=message, cwd=ROOT)
    if out.returncode:
        raise RuntimeError((out.stderr or out.stdout).strip()[:200] or "t3 failed")

    return json.loads(out.stdout)


async def request(tag: str, payload: dict[str, Any], scope: str) -> dict[str, Any] | None:
    """Send T3's server one command, or ask it for a snapshot, with a token that lasts a minute."""
    token = await run(["t3", "auth", "session", "issue", "--scope", f"orchestration:{scope}", "--ttl", "1m",
                 "--label", "Jarvis", "--token-only"])  # fmt: skip
    if token.returncode:
        raise RuntimeError(token.stderr.strip()[:200] or "T3 gave no token")

    server = json.loads((HOME / "userdata/server-runtime.json").read_text())["origin"].replace("http", "ws", 1)
    message = {"_tag": "Request", "id": "1", "tag": f"orchestration.{tag}", "payload": payload, "headers": []}
    login = {"Authorization": f"Bearer {token.stdout.strip()}"}

    async with connect(
        f"{server}/ws?orchestrationProtocol=2",
        additional_headers=login,
        open_timeout=5,
        close_timeout=1,
        max_size=16 * 1024 * 1024,
    ) as socket:
        async with asyncio.timeout(10):
            await socket.send(json.dumps(message))
            while True:
                reply = json.loads(await socket.recv())
                if reply["_tag"] == "Chunk" and tag == "subscribeShell":
                    for item in reply["values"]:
                        if item["kind"] == "snapshot":
                            return item["snapshot"]

                if reply["_tag"] == "Exit":
                    if reply["exit"]["_tag"] == "Success" and tag == "dispatchCommand":
                        return None

                    raise RuntimeError(f"T3 couldn't complete {tag}.")


async def interrupt(thread: str) -> None:
    """Ask T3 to stop a thread and whatever it handed out."""
    command = {"type": "thread.stop", "commandId": f"jarvis:{uuid4()}", "threadId": thread, "stopDelegatedTasks": True}
    await request("dispatchCommand", command, "operate")


async def directory() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read a single snapshot. Keep only the project and thread metadata needed for routing."""
    data = await request("subscribeShell", {}, "read")
    projects = {p["id"]: p for p in data["projects"] if not p.get("archivedAt") and not p.get("deletedAt")}
    threads = [
        t
        for t in data["threads"]
        if t["projectId"] in projects
        and not t.get("deletedAt")
        and not t.get("archivedAt")
        and not t.get("lineage", {}).get("parentThreadId")
    ]
    return projects, sorted(threads, key=lambda t: t.get("updatedAt") or "", reverse=True)


def destination(projects: dict[str, Any], name: str) -> dict[str, Any]:
    """Pass only a resolved T3 project id to the CLI, never a dictated path."""
    key = name.strip().casefold() or "no project"
    matches = [p for p in projects.values() if p["title"].strip().casefold() == key]
    if len(matches) != 1:
        choices = ", ".join(p["title"] for p in projects.values())
        raise ValueError(f"Can't uniquely identify {key}. Available T3 projects: {choices}.")

    return matches[0]
