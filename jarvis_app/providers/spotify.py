"""Spotify's Web API: finds music, and plays it on the user's other speakers.

Finding music only takes a key. For the speakers, log in once with .venv/bin/python -m jarvis_app.providers.spotify
"""

import asyncio
import secrets
import subprocess
import webbrowser
from typing import Any, Literal
from urllib.parse import parse_qs, urlencode

import httpx

from ..settings import secret

ACCOUNTS = "https://accounts.spotify.com"
API = "https://api.spotify.com/v1"
LOGIN = "jarvis-spotify-login"
CALLBACK = "http://127.0.0.1:8000/callback"  # where the browser returns after logging in, as in Spotify's dashboard


def key() -> tuple[str, str]:
    """The ID and secret of the user's Spotify app, from the Keychain."""
    app, password = secret("jarvis-spotify-id"), secret("jarvis-spotify-secret")
    if not (app and password):
        raise PermissionError("Spotify needs a key first: see Music in Jarvis's README.")

    return app, password


async def sign_in(**grant: str) -> dict[str, Any]:
    """Get a token for the API. It lasts an hour, so each use gets a new one."""
    async with httpx.AsyncClient(timeout=8) as client:
        response = await client.post(f"{ACCOUNTS}/api/token", data=grant, auth=await asyncio.to_thread(key))

    if response.status_code == 400:  # never logged in, or more than six months ago
        raise PermissionError("Spotify needs a new login: see Music in Jarvis's README.")

    return response.raise_for_status().json()


async def connect(**grant: str) -> httpx.AsyncClient:
    """A connection to the API that's signed in."""
    token = (await sign_in(**grant))["access_token"]
    return httpx.AsyncClient(base_url=API, timeout=8, headers={"Authorization": f"Bearer {token}"})


async def search(words: str) -> tuple[str, str]:
    """Find the artist, song, album or playlist that best fits these words.

    Jarvis signs in as an app of his own here, so this sees everything public but nothing of the user's account.

    Returns:
        What Spotify needs to play it, like ``spotify:track:...``, and what to call it.
    """
    async with await connect(grant_type="client_credentials") as client:
        query = {"q": words, "type": "artist,track,album,playlist", "limit": 1, "best_match": "true"}
        response = (await client.get("/search", params=query)).raise_for_status()

    best = response.json()["best_match"]["items"][0]
    artists = ", ".join(artist["name"] for artist in best.get("artists", []))
    return best["uri"], f"the {best['type']} {best['name']}" + (f" by {artists}" if artists else "")


async def play(kind: Literal["Computer", "Speaker"], uri: str = "") -> str | None:
    """Play on another device of the user's, through their own account.

    Args:
        kind: Which device: the first of this kind that Spotify sees.
        uri: What to play. Without it, what's playing now moves there.

    Returns:
        The device's name, or None if Spotify sees none of this kind.
    """
    login = await asyncio.to_thread(secret, LOGIN) or ""
    async with await connect(grant_type="refresh_token", refresh_token=login) as client:
        devices = (await client.get("/me/player/devices")).raise_for_status().json()["devices"]
        device = next((device for device in devices if device["type"] == kind), None)
        if not device:
            return None

        if not uri:
            response = await client.put("/me/player", json={"device_ids": [device["id"]], "play": True})
        else:
            music = {"context_uri": uri}
            if ":track:" in uri:  # on its own a song ends in silence, so play its album from there
                song = (await client.get(f"/tracks/{uri.split(':')[-1]}")).raise_for_status().json()
                music = {"context_uri": song["album"]["uri"], "offset": {"uri": song["uri"]}}

            response = await client.put("/me/player/play", params={"device_id": device["id"]}, json=music)

        response.raise_for_status()

    return device["name"]


async def log_in() -> None:
    """Have the user log in with their browser, and keep that login in the Keychain."""
    app, _ = key()
    state = secrets.token_urlsafe(16)  # comes back with the answer, to show it belongs to this request
    returned = asyncio.get_running_loop().create_future()

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Take the code out of the address the browser returns to."""
        _, _, address = (await reader.readline()).decode().partition("?")
        found = parse_qs(address.split(" ")[0])
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n\r\nYou can close this page.")
        writer.close()
        if found.get("state") == [state] and not returned.done():
            returned.set_result(found)

    scope = "user-read-playback-state user-modify-playback-state"
    query = {"client_id": app, "response_type": "code", "redirect_uri": CALLBACK, "scope": scope, "state": state}
    async with await asyncio.start_server(answer, "127.0.0.1", 8000):
        webbrowser.open(f"{ACCOUNTS}/authorize?{urlencode(query)}")
        found = await returned

    if "code" not in found:
        raise SystemExit("Spotify wasn't connected.")

    login = (await sign_in(grant_type="authorization_code", code=found["code"][0], redirect_uri=CALLBACK))[
        "refresh_token"
    ]
    command = f'add-generic-password -U -a jarvis -s {LOGIN} -w "{login}"\n'
    subprocess.run(["security", "-i"], input=command, text=True, check=True)
    print("Connected. Jarvis can play on your speakers for the next six months.")


if __name__ == "__main__":
    asyncio.run(log_in())
