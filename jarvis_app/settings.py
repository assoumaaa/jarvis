"""Paths, tuning, the audio format and Keychain secrets."""

import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CONFIG = HERE / "config"
STATIC = HERE / "web" / "static"
MODELS = ROOT / ".models"
STATE = Path.home() / "Library/Application Support/JarvisMini"  # what's the user's: profile, lamps, timers, log

WAKE_THRESHOLD = 0.55  # openWakeWord's "Hey Jarvis" score
PAUSE = 0.5  # seconds of quiet that end a phrase. At Pipecat's usual 0.2, far-away sentences were heard in pieces
QUIETEST = 0.4  # how loud speech must be, 0 to 1. At Pipecat's usual 0.6, parts of a whisper don't count
HESITATION = 1  # seconds more when your tone says there's more to come. Pipecat's usual 3 made him slow to answer
FOLLOW_UP = 5  # seconds he keeps listening without his name, after the last word from either side
VOICE = "oscar"  # or "amelia". A voice.mtv of your own replaces either: see the README
VOICE_GAIN = 2.2  # they speak quietly, except Amelia, who needs about 1
MUSIC_DIP = 20  # Spotify's volume while he's awake, 0 to 100. 100 leaves the music alone
WAITS = (5, 10)  # seconds he waits after ◐ (you stopped mid-sentence) and ○ ("give me a second")
TIMEOUT = 25  # seconds a tool can take

# All audio is 16-bit mono.
HEARING_RATE = 16000  # what the wake word, the voice detector and speech recognition take
SPEAKING_RATE = 24000
FRAME = 2560  # bytes: the 80 ms of hearing the wake word takes at a time


def secret(service: str) -> str | None:
    """A Keychain item (account "jarvis"), else None."""
    out = subprocess.run(
        ["security", "find-generic-password", "-a", "jarvis", "-s", service, "-w"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    return out.stdout.strip() or None
