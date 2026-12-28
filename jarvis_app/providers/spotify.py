"""Spotify's catalogue, through its Web API. It only finds music: the Spotify app plays it."""

import asyncio

import httpx

from ..settings import secret

TOKEN = "https://accounts.spotify.com/api/token"
SEARCH = "https://api.spotify.com/v1/search"


async def search(words: str) -> tuple[str, str] | None:
    """Find the artist, song, album or playlist that best fits these words.

    Jarvis signs in as an app of his own, so this sees everything public but nothing of the user's account.

    Returns:
        What the app needs to play it, like ``spotify:track:...``, and what to call it. None without a key.
    """
    names = ("jarvis-spotify-id", "jarvis-spotify-secret")
    key, password = await asyncio.gather(*(asyncio.to_thread(secret, name) for name in names))
    if not (key and password):
        return None

    async with httpx.AsyncClient(timeout=8) as client:
        response = await client.post(TOKEN, data={"grant_type": "client_credentials"}, auth=(key, password))
        response.raise_for_status()
        response = await client.get(
            SEARCH,
            params={"q": words, "type": "artist,track,album,playlist", "limit": 1, "best_match": "true"},
            headers={"Authorization": f"Bearer {response.json()['access_token']}"},
        )
        response.raise_for_status()

    best = response.json()["best_match"]["items"][0]
    artists = ", ".join(artist["name"] for artist in best.get("artists", []))
    return best["uri"], f"the {best['type']} {best['name']}" + (f" by {artists}" if artists else "")
