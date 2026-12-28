"""Jarvis's own session in the Ardia browser."""

import asyncio
import json
from subprocess import DEVNULL, PIPE
from typing import Any

from ._cli import environment

COMMAND = ["ardia", "mcp", "--session", "jarvis"]
LONGEST = 64 * 1024 * 1024  # bytes in one answer: a whole page comes as a single line


class Ardia:
    """Runs page commands through one `ardia mcp` process, asked one thing at a time: the commands share a tab.

    The process starts with the first command and is kept, so the next ones take milliseconds. If it stops, or a
    command is cancelled halfway, the next command starts a new one.
    """

    def __init__(self) -> None:
        """Start with no process running."""
        self._process: asyncio.subprocess.Process | None = None
        self._requests = 0  # sent to this process: each answer carries the number of its request

    async def act(self, command: str, *args: str) -> tuple[bool, str]:
        """Run one `ardia browse` command: whether it worked, and what it said."""
        try:
            if self._process is None or self._process.returncode is not None:
                await self._start()

            result = await self._request("tools/call", name="browser_act", arguments={"command": command, "args": args})
        except BaseException:  # cancelled, too: its answer could still come, and be taken for the next one's
            self.close()
            raise

        text = "\n".join(part["text"] for part in result["content"] if part["type"] == "text")
        return not result.get("isError"), text.strip()

    def close(self) -> None:
        """Stop the process. The tab belongs to Ardia, so it stays open."""
        if self._process and self._process.returncode is None:
            self._process.kill()

        self._process = None

    async def _start(self) -> None:
        """Start the process, and shake hands as MCP asks."""
        self._requests = 0
        self._process = await asyncio.create_subprocess_exec(
            *COMMAND, stdin=PIPE, stdout=PIPE, stderr=DEVNULL, env=environment(), limit=LONGEST
        )
        client = {"name": "jarvis", "version": "1"}
        await self._request("initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo=client)
        await self._send(method="notifications/initialized")

    async def _request(self, method: str, **params: Any) -> dict[str, Any]:
        """Send a request and wait for its answer, past any notifications."""
        self._requests += 1
        await self._send(id=self._requests, method=method, params=params)
        while line := await self._process.stdout.readline():
            reply = json.loads(line)
            if reply.get("id") == self._requests:
                return reply["result"]

        raise ConnectionError("Ardia's MCP server stopped")

    async def _send(self, **message: Any) -> None:
        """Write one JSON-RPC message."""
        self._process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        await self._process.stdin.drain()
