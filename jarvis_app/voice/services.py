"""Speech in and out as Pipecat services, both on the Mac: Transcribe hears and NeuTTS speaks."""

import asyncio
import functools
import re
import time
from collections.abc import AsyncGenerator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import Frame, TranscriptionFrame, TTSAudioRawFrame
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.transcriptions.language import Language
from pipecat.utils.time import time_now_iso8601

from ..settings import HEARING_RATE, MODELS, PAUSE, QUIETEST, SPEAKING_RATE, STATE, VOICE, VOICE_GAIN

TRANSCRIBE = MODELS / "cohere-transcribe-2.0"  # Cohere's, on the Mac's graphics chip: ~0.1 s a sentence
WORKER = ThreadPoolExecutor(1, "transcribe")  # one transcription at a time
NEUTTS = MODELS / "neutts-mini-1"
OWN_VOICE = STATE / "voice.mtv"  # yours, if there is one: see the README
NAME = "own" if OWN_VOICE.exists() else VOICE
SPEAKER = ThreadPoolExecutor(1, "speak")  # a cancelled reply can leave a sentence finishing here
CALLED = re.compile(r"j[ae]r[vb]|\warvis")  # "Jarvis", or misheard: "Jervis", "Jarbes", "Tarvis". Not "Paris" or "jar"


def addressed(text: str) -> bool:
    """Worth asking the model about: his name, or how it was misheard, among the first or last two words ("Hey
    Jarvis, ...", "Good night, Jarvis"). Whether it was said to him, the model can tell: see tools/ignore.py."""
    words = re.findall(r"[a-z']+", text.lower())
    return any(CALLED.match(word) for word in words[:2] + words[-2:])


def voice_detector() -> SileroVADAnalyzer:
    """Tells speech from other sound, and where a phrase ends."""
    detector = SileroVADAnalyzer(sample_rate=HEARING_RATE, params=VADParams(stop_secs=PAUSE, min_volume=QUIETEST))
    detector.set_sample_rate(HEARING_RATE)
    return detector


@functools.cache
def recogniser() -> Any:
    """The speech recognition model, loaded and warmed up once."""
    from mlx_audio.stt.utils import load_model

    model = load_model(str(TRANSCRIBE))
    model.generate(np.zeros(HEARING_RATE), language="en")  # the first one is slower
    return model


def transcribe(pcm: bytes) -> str:
    """The words in some speech. It blocks, so it runs in WORKER."""
    audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    limit = 8 + int(8 * len(audio) / HEARING_RATE)  # tokens: more than 8 a second isn't speech but the model looping
    return recogniser().generate(audio, language="en", max_tokens=limit).text.strip()


async def transcribed(pcm: bytes) -> str:
    """The words in some speech, while everything else goes on."""
    return await asyncio.get_running_loop().run_in_executor(WORKER, transcribe, pcm)


class TranscribeSTT(SegmentedSTTService):
    """Transcribes each phrase the voice detector finds. Audio never leaves the Mac."""

    def __init__(self, **kwargs: Any) -> None:
        """Describe the model to Pipecat. It loads in recogniser().

        Args:
            **kwargs: Passed on to Pipecat's service.
        """
        settings = STTSettings(model=TRANSCRIBE.name, language=Language.EN)
        super().__init__(settings=settings, ttfs_p99_latency=PAUSE + 0.3, **kwargs)  # after your last word

    @property
    def wants_wav_segments(self) -> bool:
        """No: raw 16-bit PCM."""
        return False

    @property
    def segment_sample_rate(self) -> int:
        """What the model takes."""
        return HEARING_RATE

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame, None]:
        """Transcribe one phrase. Silence and noise give nothing."""
        began = time.monotonic()
        text = await transcribed(audio)
        length, took = len(audio) / (2 * HEARING_RATE), (time.monotonic() - began) * 1000
        logger.info(f"heard  {length:4.1f} s | in {took:.0f} ms")

        if text:
            yield TranscriptionFrame(text, self._user_id, time_now_iso8601())


@functools.cache
def voice() -> Any:
    """The speech model with his voice, loaded and warmed up once."""
    from neutts import NeuTTSMini, neutts_mini

    neutts_mini.print = lambda *_: None  # it announces a seed per sentence, and stdout is the menu bar app's
    model = NeuTTSMini(str(NEUTTS), language="en-GB", telemetry=False)

    if NAME == "own":  # with the words said in its recording beside it
        model.add_voice(NAME, str(OWN_VOICE), OWN_VOICE.with_suffix(".txt").read_text().strip())

    model.infer("Ready.", speaker=NAME)  # the first one is slower
    return model


def speak(text: str) -> bytes:
    """A sentence as 16-bit audio. It blocks, so it runs in SPEAKER."""
    audio = voice().infer(text, speaker=NAME)
    return (np.tanh(VOICE_GAIN * audio) * 32767).astype("<i2").tobytes()  # louder, without clipping


class NeuTTS(TTSService):
    """A whole sentence at a time: making one takes about a tenth of a second."""

    def __init__(self, **kwargs: Any) -> None:
        """Describe the model to Pipecat. It loads in voice().

        Args:
            **kwargs: Passed on to Pipecat's service.
        """
        settings = TTSSettings(model=NEUTTS.name, voice=NAME, language=Language.EN)
        super().__init__(
            push_start_frame=True,
            push_stop_frames=True,
            sample_rate=SPEAKING_RATE,
            settings=settings,
            **kwargs,
        )

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        """Speak one sentence. What can't be pronounced becomes a moment of silence."""
        began = time.monotonic()
        try:
            audio = await asyncio.get_running_loop().run_in_executor(SPEAKER, speak, text)
        except ValueError as error:  # nothing to pronounce, like an emoji, or far too long. It doesn't quote the text
            logger.warning(f"say    nothing: {error}")
            audio = bytes(SPEAKING_RATE // 5)  # 0.1 s of silence: he goes back to sleep only after speaking

        logger.info(f"say    {len(text)} characters | in {(time.monotonic() - began) * 1000:.0f} ms")
        yield TTSAudioRawFrame(audio, SPEAKING_RATE, 1, context_id=context_id)
