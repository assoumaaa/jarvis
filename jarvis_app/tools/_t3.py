"""T3's local thread CLI and the two operations it lacks: project discovery and stop."""

import json
import time
from pathlib import Path
from uuid import uuid4

from websockets.sync.client import connect

from ..agent.deadline import remaining
from ..settings import ROOT
from ._cli import run

HOME = Path.home() / ".t3"


def cli(*args, message=""):
    out = run(["t3", "thread", *args, "--json", *(["-"] if message else [])], input=message, cwd=ROOT)
    if out.returncode:
        raise RuntimeError((out.stderr or out.stdout).strip()[:200] or "t3 failed")

    return json.loads(out.stdout)


def request(tag, payload, scope):
    token = run(["t3", "auth", "session", "issue", "--scope", f"orchestration:{scope}", "--ttl", "1m",
                 "--label", "Jarvis", "--token-only"])  # fmt: skip
    if token.returncode:
        raise RuntimeError(token.stderr.strip()[:200] or "T3 gave no token")

    server = json.loads((HOME / "userdata/server-runtime.json").read_text())["origin"].replace("http", "ws", 1)
    message = {"_tag": "Request", "id": "1", "tag": f"orchestration.{tag}", "payload": payload, "headers": []}
    login = {"Authorization": f"Bearer {token.stdout.strip()}"}

    with connect(
        f"{server}/ws?orchestrationProtocol=2",
        additional_headers=login,
        open_timeout=remaining(5),
        close_timeout=1,
        max_size=16 * 1024 * 1024,
    ) as socket:
        remaining()  # A cancelled stop must not dispatch after the socket connects.
        socket.send(json.dumps(message))
        deadline = time.monotonic() + remaining(10)

        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("T3 response timed out")

            reply = json.loads(socket.recv(timeout=remaining(left)))
            if reply["_tag"] == "Chunk" and tag == "subscribeShell":
                for item in reply["values"]:
                    if item["kind"] == "snapshot":
                        return item["snapshot"]

            if reply["_tag"] == "Exit":
                if reply["exit"]["_tag"] == "Success" and tag == "dispatchCommand":
                    return

                raise RuntimeError(f"T3 couldn't complete {tag}.")


def interrupt(thread):
    command = {"type": "thread.stop", "commandId": f"jarvis:{uuid4()}", "threadId": thread, "stopDelegatedTasks": True}
    request("dispatchCommand", command, "operate")


def directory():
    """Read a single snapshot. Keep only the project and thread metadata needed for routing."""
    data = request("subscribeShell", {}, "read")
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


def destination(projects, name):
    """Pass only a resolved T3 project id to the CLI, never a dictated path."""
    key = name.strip().casefold() or "no project"
    matches = [p for p in projects.values() if p["title"].strip().casefold() == key]
    if len(matches) != 1:
        choices = ", ".join(p["title"] for p in projects.values())
        raise ValueError(f"Can't uniquely identify {key}. Available T3 projects: {choices}.")

    return matches[0]
