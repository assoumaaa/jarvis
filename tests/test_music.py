"""Music, with the Spotify app mocked."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx

from jarvis_app import store
from jarvis_app.providers import spotify as catalogue
from jarvis_app.tools import spotify


class Music(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(store, "STATE", Path(self.enterContext(tempfile.TemporaryDirectory()))))
        store.save("spotify.json", {"Relax": "https://open.spotify.com/playlist/abc?si=1"})
        self.running, self.player, self.volume, self.told = "true", "playing", 80, []
        self.enterContext(patch.object(spotify, "osa", self.osa))
        self.search = self.enterContext(patch.object(spotify, "search", AsyncMock(return_value=None)))
        self.jarvis = Mock(on_wake=[], background=self.background)
        self.spotify = spotify.create(self.jarvis)
        self.addAsyncCleanup(self.quit)

    def background(self, work):
        self.following = asyncio.create_task(work)

    async def quit(self):
        self.following.cancel()
        await asyncio.wait([self.following])

    async def wake(self, awake):
        """Wake him or put him to sleep, and let the music follow."""
        self.jarvis.on_wake[0](awake)
        for _ in range(20):
            await asyncio.sleep(0)

    async def osa(self, script):
        await asyncio.sleep(0)  # as a real command would, let something else run
        command = script.removeprefix('tell application "Spotify" to ')
        if command.startswith("set sound volume to "):
            self.volume = int(command.split()[-1])
            self.volume -= 0 < self.volume < 100  # as Spotify rounds
        elif command not in ("player state", "sound volume") and "running" not in command:
            self.told.append(command)
        return {"player state": self.player, "sound volume": str(self.volume)}.get(command, self.running)

    async def test_a_saved_name_plays_without_a_search(self):
        reply = await self.spotify("play", "relax")
        self.assertEqual((reply.status, reply.detail, reply.standby), ("ok", "Playing relax.", "after_reply"))
        self.assertEqual(self.told, ['play track "spotify:playlist:abc"'])
        self.search.assert_not_called()

    async def test_anything_else_is_searched_for(self):
        self.search.return_value = "spotify:artist:123", "the artist Fairuz"
        self.assertEqual((await self.spotify("play", "Fairuz")).detail, "Playing the artist Fairuz.")
        self.search.assert_called_once_with("Fairuz")
        self.assertEqual(self.told, ['play track "spotify:artist:123"'])

    async def test_without_a_key_only_saved_names_play(self):
        reply = await self.spotify("play", "Workout")
        self.assertEqual(reply.status, "error")
        self.assertIn("Saved: relax", reply.detail)
        self.assertEqual(self.told, [])

    async def test_a_typo_in_the_file_isnt_no_playlists(self):
        (store.STATE / "spotify.json").write_text('{"Relax": "link",}')
        self.assertIn("Can't read", (await self.spotify("play", "Relax")).detail)
        (store.STATE / "spotify.json").unlink()
        self.assertIn("Saved: none", (await self.spotify("play", "Relax")).detail)

    async def test_only_play_opens_a_closed_spotify(self):
        self.running = "false"
        for action in ("pause", "next", "louder"):
            self.assertEqual((await self.spotify(action)).detail, "Spotify isn't open.")
        self.assertEqual((self.told, self.volume), ([], 80))
        await self.spotify("play")
        self.assertEqual(self.told, ["play"])

    async def test_a_volume_set_by_hand_is_kept(self):
        await self.wake(True)
        self.volume = 5
        await self.wake(False)
        self.assertEqual(self.volume, 5)

    async def test_stopping_him_mid_dip_brings_the_volume_back(self):
        await self.wake(True)
        await self.quit()
        self.assertEqual(self.volume, 80)

    async def test_the_music_dips_while_he_is_awake(self):
        for _ in range(3):  # and doesn't end up quieter each time
            await self.wake(True)
            self.assertLessEqual(self.volume, spotify.MUSIC_DIP)
            await self.wake(False)
            self.assertEqual(self.volume, 80)

    async def test_louder_during_a_dip_counts_from_the_real_volume(self):
        await self.wake(True)
        await self.spotify("louder")
        await self.wake(False)
        self.assertEqual(self.volume, 95)

    async def test_paused_music_is_left_alone(self):
        self.player = "paused"
        await self.wake(True)
        self.assertEqual(self.volume, 80)

    async def test_quitting_it_mid_dip_doesnt_open_it_again(self):
        await self.wake(True)
        self.running = "false"
        await self.wake(False)
        self.assertLessEqual(self.volume, spotify.MUSIC_DIP)  # told nothing
        self.running = "true"
        await self.wake(False)
        self.assertEqual(self.volume, 80)

    async def test_skipping_two_songs_skips_two(self):
        await self.spotify("next", steps=2)
        self.assertEqual(self.told, ["next track"] * 2)


class Search(unittest.IsolatedAsyncioTestCase):
    """Finding music, with Spotify's Web API mocked."""

    async def search(self, best, keys=("id", "secret")):
        self.asked = []

        def answer(request):
            self.asked.append(request)
            return httpx.Response(200, json={"access_token": "abc", "best_match": {"items": [best]}})

        client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        with (
            patch.object(catalogue, "secret", side_effect=keys),
            patch.object(catalogue.httpx, "AsyncClient", return_value=client),
        ):
            return await catalogue.search("one dance")

    async def test_the_best_match_and_what_to_call_it(self):
        song = {"type": "track", "name": "One Dance", "uri": "spotify:track:1", "artists": [{"name": "Drake"}]}
        self.assertEqual(await self.search(song), ("spotify:track:1", "the track One Dance by Drake"))
        self.assertEqual(self.asked[1].url.params["q"], "one dance")
        self.assertEqual(self.asked[1].headers["Authorization"], "Bearer abc")
        artist = {"type": "artist", "name": "Drake", "uri": "spotify:artist:2"}
        self.assertEqual(await self.search(artist), ("spotify:artist:2", "the artist Drake"))

    async def test_without_a_key_nothing_is_sent(self):
        self.assertIsNone(await self.search({}, keys=("id", None)))
        self.assertEqual(self.asked, [])
