"""Music, with the Spotify app mocked."""

import asyncio
import functools
import json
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
        self.search = self.enterContext(patch.object(spotify, "search", AsyncMock()))
        self.elsewhere = self.enterContext(patch.object(spotify, "play", AsyncMock(return_value="Kitchen")))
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

    async def test_it_plays_on_another_speaker_when_asked(self):
        await self.wake(True)
        reply = await self.spotify("play", "relax", on="speaker")
        self.assertEqual((reply.status, reply.detail), ("ok", "Playing relax on Kitchen."))
        self.elsewhere.assert_called_once_with("Speaker", "spotify:playlist:abc")
        self.assertEqual(self.volume, 80)  # the Mac isn't left quiet
        await self.wake(True)
        self.elsewhere.return_value = None
        self.assertEqual((await self.spotify("play", on="speaker")).status, "error")
        self.assertLessEqual(self.volume, spotify.MUSIC_DIP)  # still quiet, as he's still listening

    async def test_the_app_opens_to_control_the_speaker(self):
        self.running = "false"
        await self.spotify("play", on="speaker")
        self.elsewhere.assert_called_once_with("Speaker", "")
        self.assertEqual(self.told, ["launch"])

    async def test_back_on_the_mac(self):
        await self.spotify("play", on="mac")
        self.elsewhere.assert_called_once_with("Computer", "")
        self.running = "false"  # Spotify can't see a closed app, but opening it plays here
        await self.spotify("play", on="mac")
        self.elsewhere.assert_called_once()
        self.assertEqual(self.told, ["launch", "play"])

    async def test_a_typo_in_the_file_isnt_no_playlists(self):
        (store.STATE / "spotify.json").write_text('{"Relax": "link",}')
        self.assertIn("Can't read", (await self.spotify("play", "Relax")).detail)
        (store.STATE / "spotify.json").unlink()
        self.search.return_value = "spotify:track:1", "the track Relax"
        self.assertEqual((await self.spotify("play", "Relax")).detail, "Playing the track Relax.")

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

    async def test_an_exact_volume_also_waits_for_the_dip_to_end(self):
        self.assertEqual((await self.spotify("volume")).status, "needs_input")
        self.assertEqual((await self.spotify("volume", level=50)).detail, "Volume 50.")
        self.assertIn(self.volume, (49, 50))
        await self.wake(True)
        await self.spotify("volume", level=70)
        self.assertLessEqual(self.volume, spotify.MUSIC_DIP)
        await self.wake(False)
        self.assertEqual(self.volume, 70)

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

    async def test_he_sleeps_after_his_reply_so_the_music_comes_back(self):
        for action in ("louder", "quieter", "volume", "next", "previous"):
            self.assertEqual((await self.spotify(action, level=50)).standby, "after_reply")
        self.assertIsNone((await self.spotify("pause")).standby)

    async def test_shuffle_goes_on_and_off(self):
        for action in ("shuffle_on", "shuffle_off"):
            self.assertEqual((await self.spotify(action)).status, "ok")
        self.assertEqual(self.told, ["set shuffling to true", "set shuffling to false"])

    async def test_skipping_two_songs_skips_two(self):
        await self.spotify("next", steps=2)
        self.assertEqual(self.told, ["next track"] * 2)


class WebAPI(unittest.IsolatedAsyncioTestCase):
    """Finding music and playing it on other devices, with Spotify's Web API mocked."""

    def setUp(self):
        self.asked, self.signs_in = [], True
        self.answers = {
            "/v1/me/player/devices": {
                "devices": [
                    {"id": "1", "type": "Computer", "name": "Mac"},
                    {"id": "2", "type": "Speaker", "name": "Echo"},
                ]
            },
            "/v1/tracks/one": {"uri": "spotify:track:one", "album": {"uri": "spotify:album:views"}},
        }
        self.enterContext(patch.object(catalogue, "secret", side_effect=lambda name: name))
        client = functools.partial(httpx.AsyncClient, transport=httpx.MockTransport(self.answer))
        self.enterContext(patch.object(catalogue.httpx, "AsyncClient", client))

    def answer(self, request):
        if request.url.path == "/api/token":
            return httpx.Response(200, json={"access_token": "abc"}) if self.signs_in else httpx.Response(400)

        self.assertEqual(request.headers["Authorization"], "Bearer abc")
        self.asked.append(request)
        return httpx.Response(200, json=self.answers.get(request.url.path, {}))

    async def test_the_best_match_and_what_to_call_it(self):
        best = {"type": "track", "name": "One Dance", "uri": "spotify:track:one", "artists": [{"name": "Drake"}]}
        self.answers["/v1/search"] = {"best_match": {"items": [best]}}
        self.assertEqual(await catalogue.search("one dance"), ("spotify:track:one", "the track One Dance by Drake"))
        self.assertEqual(self.asked[0].url.params["q"], "one dance")
        self.answers["/v1/search"]["best_match"]["items"] = [{"type": "artist", "name": "Drake", "uri": "x"}]
        self.assertEqual(await catalogue.search("drake"), ("x", "the artist Drake"))

    async def test_playing_on_a_speaker(self):
        self.assertEqual(await catalogue.play("Speaker", "spotify:artist:drake"), "Echo")
        self.assertEqual(self.asked[-1].url.params["device_id"], "2")
        self.assertEqual(json.loads(self.asked[-1].content), {"context_uri": "spotify:artist:drake"})

    async def test_a_song_goes_on_with_its_album(self):
        await catalogue.play("Speaker", "spotify:track:one")
        music = {"context_uri": "spotify:album:views", "offset": {"uri": "spotify:track:one"}}
        self.assertEqual(json.loads(self.asked[-1].content), music)

    async def test_without_music_what_plays_now_moves(self):
        self.assertEqual(await catalogue.play("Computer"), "Mac")
        self.assertEqual(self.asked[-1].url.path, "/v1/me/player")
        self.assertEqual(json.loads(self.asked[-1].content), {"device_ids": ["1"], "play": True})

    async def test_a_missing_speaker_plays_nothing(self):
        self.answers["/v1/me/player/devices"] = {"devices": []}
        self.assertIsNone(await catalogue.play("Speaker", "spotify:artist:drake"))
        self.assertEqual(len(self.asked), 1)

    async def test_a_missing_key_or_an_old_login_says_so(self):
        self.signs_in = False
        with self.assertRaisesRegex(PermissionError, "new login"):
            await catalogue.play("Speaker")
        with patch.object(catalogue, "secret", return_value=None), self.assertRaisesRegex(PermissionError, "key"):
            await catalogue.search("drake")
        self.assertEqual(self.asked, [])
