"""A read-only status page for any screen with a browser on your Wi-Fi: what Jarvis is doing and how loud he is.

Only the mode and a number go out: no audio, words or tools. The link carries a private code.
"""

import asyncio
import json
import secrets
import socket
from ipaddress import IPv4Address, ip_network

from websockets.asyncio.server import ServerConnection, broadcast, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from .. import menu
from ..settings import STATE, STATIC

PORT = 8766
NETWORKS = [ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
FILES = {"": ("display.html", "text/html; charset=utf-8"), "hud.js": ("hud.js", "text/javascript"),
         "display.js": ("display.js", "text/javascript")}  # fmt: skip


def address() -> str | None:
    """This Mac's address on a private network, or None. Connecting a UDP socket sends nothing."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))
            ip = sock.getsockname()[0]
    except OSError:  # no network
        return None

    return ip if any(IPv4Address(ip) in net for net in NETWORKS) else None


def display_code() -> str:
    """The private code in the link, made once and kept."""
    path = STATE / "display-code"
    if not path.exists():
        path.touch(mode=0o600)
        path.write_text(str(secrets.randbelow(9_000_000_000) + 1_000_000_000))

    return path.read_text().strip()


class Display:
    """The page and the connections it's open on."""

    def __init__(self) -> None:
        """Start with him off and nobody watching."""
        self.clients = set()
        self.state = '["off",0]'
        self.path = f"/{display_code()}/"

    def update(self, mode: str, level: int = 0) -> None:
        """Tell every open page what he's doing, and how loud he is, 0 to 100."""
        self.state = json.dumps([mode, level])
        broadcast(self.clients, self.state)

    async def client(self, ws: ServerConnection) -> None:
        """Keep one page up to date until it closes, or says anything."""
        self.clients.add(ws)
        try:
            await ws.send(self.state)
            async for _ in ws:  # a display only listens
                return await ws.close(1008)
        except ConnectionClosed:
            pass
        finally:
            self.clients.discard(ws)

    def route(self, conn: ServerConnection, request: Request) -> Response | None:
        """Answer a request for one of its own files, or let the WebSocket through. The rest isn't found."""
        if request.path == self.path.rstrip("/"):  # old bookmarks had no trailing slash
            response = conn.respond(307, "")
            response.headers["Location"] = self.path
            return response

        if request.path == self.path + "live":
            return None  # the WebSocket

        if not request.path.startswith(self.path) or request.path[len(self.path) :] not in FILES:
            return conn.respond(404, "Not found")

        file, mime = FILES[request.path[len(self.path) :]]
        body = (STATIC / file).read_bytes()
        headers = {"Content-Type": mime, "Content-Length": str(len(body)), "Cache-Control": "no-store"}
        return Response(200, "OK", Headers(headers), body)

    async def run(self) -> None:
        """Serve on the Wi-Fi address, following it if it changes."""
        while True:
            ip = address()
            if ip:
                try:
                    async with serve(self.client, ip, PORT, process_request=self.route, max_size=128):
                        menu.display(f"http://{ip}:{PORT}{self.path}")
                        while ip == address():
                            await asyncio.sleep(20)
                except OSError:
                    pass

            menu.display(None)
            await asyncio.sleep(10)
