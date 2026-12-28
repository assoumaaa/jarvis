"""Music, with the Spotify app mocked."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from jarvis_app import store
from jarvis_app.tools import spotify


class Music(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(store, "STATE", Path(self.enterContext(tempfile.TemporaryDirectory()))))
        store.save("spotify.json", {"Relax": "https://open.spotify.com/playlist/abc?si=1"})
        self.running, self.player, self.volume, self.told = "true", "playing", 80, []
        self.enterContext(patch.object(spotify, "osa", self.osa))
        self.quit = self.enterContext(patch.object(spotify, "atexit")).register
        pool = self.enterContext(patch.object(spotify, "ThreadPoolExecutor")).return_value
        pool.submit.side_effect = lambda function, *args: function(*args)
        self.jarvis = Mock(on_wake=[])
        self.spotify = spotify.create(self.jarvis)
        self.wake = self.jarvis.on_wake[0]

    def osa(self, script):
        command = script.removeprefix('tell application "Spotify" to ')
        if command.startswith("set sound volume to "):
            self.volume = int(command.split()[-1])
            self.volume -= 0 < self.volume < 100  # as Spotify rounds
        elif command not in ("player state", "sound volume") and "running" not in command:
            self.told.append(command)
        return {"player state": self.player, "sound volume": str(self.volume)}.get(command, self.running)

    def test_only_a_saved_playlist_plays(self):
        self.assertIn("Saved: relax", self.spotify("play", "Workout").detail)
        self.assertEqual(self.told, [])
        reply = self.spotify("play", "relax")
        self.assertIn("relax", reply.detail)
        self.assertEqual(self.told, ['play track "spotify:playlist:abc"'])
        self.assertEqual(reply.standby, "after_reply")

    def test_a_typo_in_the_file_isnt_no_playlists(self):
        (store.STATE / "spotify.json").write_text('{"Relax": "link",}')
        self.assertIn("Can't read", self.spotify("play", "Relax").detail)
        (store.STATE / "spotify.json").unlink()
        self.assertIn("Saved: none", self.spotify("play", "Relax").detail)

    def test_only_play_opens_a_closed_spotify(self):
        self.running = "false"
        for action in ("pause", "next", "louder"):
            self.assertEqual(self.spotify(action).detail, "Spotify isn't open.")
        self.assertEqual((self.told, self.volume), ([], 80))
        self.spotify("play")
        self.assertEqual(self.told, ["play"])

    def test_a_volume_set_by_hand_is_kept(self):
        self.wake(True)
        self.volume = 5
        self.wake(False)
        self.assertEqual(self.volume, 5)

    def test_stopping_him_mid_dip_brings_the_volume_back(self):
        self.wake(True)
        stop, *args = self.quit.call_args.args
        stop(*args)
        self.assertEqual(self.volume, 80)

    def test_the_music_dips_while_he_is_awake(self):
        for _ in range(3):  # and doesn't end up quieter each time
            self.wake(True)
            self.assertLessEqual(self.volume, spotify.MUSIC_DIP)
            self.wake(False)
            self.assertEqual(self.volume, 80)

    def test_louder_during_a_dip_counts_from_the_real_volume(self):
        self.wake(True)
        self.spotify("louder")
        self.wake(False)
        self.assertEqual(self.volume, 95)

    def test_paused_music_is_left_alone(self):
        self.player = "paused"
        self.wake(True)
        self.assertEqual(self.volume, 80)

    def test_quitting_it_mid_dip_doesnt_open_it_again(self):
        self.wake(True)
        self.running = "false"
        self.wake(False)
        self.assertLessEqual(self.volume, spotify.MUSIC_DIP)  # told nothing
        self.running = "true"
        self.wake(False)
        self.assertEqual(self.volume, 80)

    def test_skipping_two_songs_skips_two(self):
        self.spotify("next", steps=2)
        self.assertEqual(self.told, ["next track"] * 2)
