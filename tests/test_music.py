"""Music, with the Spotify app mocked."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from jarvis_app import store
from jarvis_app.tools import spotify


class Music(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(store, "STATE", Path(self.enterContext(tempfile.TemporaryDirectory()))))
        store.save("spotify.json", {"Relax": "https://open.spotify.com/playlist/abc?si=1"})
        self.running, self.player, self.volume, self.told = "true", "playing", 80, []
        self.enterContext(patch.object(spotify, "osa", self.osa))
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

    async def test_only_a_saved_playlist_plays(self):
        self.assertIn("Saved: relax", (await self.spotify("play", "Workout")).detail)
        self.assertEqual(self.told, [])
        reply = await self.spotify("play", "relax")
        self.assertIn("relax", reply.detail)
        self.assertEqual(self.told, ['play track "spotify:playlist:abc"'])
        self.assertEqual(reply.standby, "after_reply")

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
