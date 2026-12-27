"""One `ardia mcp` process, started when first needed and kept, so a page command takes milliseconds."""

import contextlib
import json
import queue
import subprocess
import threading
import time

from ..agent.deadline import remaining
from ._cli import environment

COMMAND = ["ardia", "mcp", "--session", "jarvis"]
_lock = threading.Lock()  # one command at a time: they share a tab
_server = None


class Server:
    def __init__(self):
        self.process = subprocess.Popen(
            COMMAND,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=environment(),
            text=True,
        )
        self.lines, self.calls, self.ready = queue.Queue(), 0, False
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        with self.process.stdout as answers:
            for line in answers:
                self.lines.put(line)

        self.lines.put("")  # it stopped

    def close(self):
        self.process.kill()
        self.process.wait()
        with contextlib.suppress(OSError):  # a message it never read
            self.process.stdin.close()

    def send(self, **message):
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.process.stdin.flush()

    def request(self, method, **params):
        end = time.monotonic() + remaining()  # raises if cancelled, before anything is sent
        self.calls += 1
        self.send(id=self.calls, method=method, params=params)
        while time.monotonic() < end:
            try:
                line = self.lines.get(timeout=min(0.1, remaining()))  # briefly, to notice a cancelled request
            except queue.Empty:
                continue

            if not line:
                raise ConnectionError("Ardia's MCP server stopped")

            reply = json.loads(line)
            if reply.get("id") == self.calls:
                return reply["result"]

        raise TimeoutError("Ardia didn't answer")

    def act(self, command, args):
        if not self.ready:
            client = {"name": "jarvis", "version": "1"}
            self.request("initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo=client)
            self.send(method="notifications/initialized")
            self.ready = True

        return self.request("tools/call", name="browser_act", arguments={"command": command, "args": args})


def act(command, *args):
    """Run one `ardia browse` command in Jarvis's session: whether it worked, and what it said."""
    global _server
    with _lock:
        remaining()  # cancelled while waiting for the last one
        if _server and _server.process.poll() is not None:  # it stopped by itself, say as Ardia updated
            _server.close()
            _server = None

        _server = _server or Server()

        try:
            result = _server.act(command, args)
        except Exception:
            _server.close()  # its answer could still come. The tab belongs to Ardia, so it stays open
            _server = None
            raise

    text = "\n".join(part["text"] for part in result["content"] if part["type"] == "text")
    return not result.get("isError"), text.strip()
