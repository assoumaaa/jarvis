"""Speech in and out as Pipecat services: Transcribe on the Mac, Benedict from Telnyx, Kokoro offline."""

import asyncio
import functools
import re
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

import httpx
import numpy as np
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import TranscriptionFrame, TTSAudioRawFrame
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.transcriptions.language import Language
from pipecat.utils.time import time_now_iso8601

from ..providers import telnyx
from ..settings import HEARING_RATE, MODELS, PAUSE, QUIETEST, SPEAKING_RATE

TRANSCRIBE = MODELS / "cohere-transcribe-2.0"  # Cohere's, on the Mac's graphics chip: ~0.1 s a sentence
WORKER = ThreadPoolExecutor(1, "transcribe")  # one transcription at a time
KOKORO = ThreadPoolExecutor(1, "kokoro")  # a cancelled reply can leave a synthesis finishing here
ALIKE = 0.65  # how close to "jarvis" a word must be, 0 to 1. "Jarbis" and "Travis" are, ordinary words aren't


def addressed(text):
    """Worth asking the model about: his name, or how it was misheard, among the first or last two words ("Hey
    Jarvis, ...", "Good night, Jarvis"). Whether it was said to him, the model can tell: see tools/ignore.py."""
    words = re.findall(r"[a-z']+", text.lower())
    return any(SequenceMatcher(None, "jarvis", word).ratio() >= ALIKE for word in words[:2] + words[-2:])


def voice_detector():
    """Tells speech from other sound, and where a phrase ends."""
    detector = SileroVADAnalyzer(sample_rate=HEARING_RATE, params=VADParams(stop_secs=PAUSE, min_volume=QUIETEST))
    detector.set_sample_rate(HEARING_RATE)
    return detector


@functools.cache
def recogniser():
    from mlx_audio.stt.utils import load_model

    model = load_model(str(TRANSCRIBE))
    model.generate(np.zeros(HEARING_RATE), language="en")  # the first one is slower
    return model


def transcribe(pcm):
    audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    limit = 8 + int(8 * len(audio) / HEARING_RATE)  # tokens: more than 8 a second isn't speech but the model looping
    return recogniser().generate(audio, language="en", max_tokens=limit).text.strip()


async def transcribed(pcm):
    return await asyncio.get_running_loop().run_in_executor(WORKER, transcribe, pcm)


class TranscribeSTT(SegmentedSTTService):
    """Transcribes each phrase the voice detector finds. Audio never leaves the Mac."""

    def __init__(self, **kwargs):
        settings = STTSettings(model=TRANSCRIBE.name, language=Language.EN)
        super().__init__(settings=settings, ttfs_p99_latency=PAUSE + 0.3, **kwargs)  # after your last word

    @property
    def wants_wav_segments(self):
        return False  # raw 16-bit PCM

    @property
    def segment_sample_rate(self):
        return HEARING_RATE

    async def run_stt(self, audio: bytes):
        began = time.monotonic()
        text = await transcribed(audio)
        length, took = len(audio) / (2 * HEARING_RATE), (time.monotonic() - began) * 1000
        logger.info(f"heard  {length:4.1f} s | in {took:.0f} ms | {text!r}")
        if text:
            yield TranscriptionFrame(text, self._user_id, time_now_iso8601())


@functools.cache
def kokoro():
    from kokoro_onnx import Kokoro

    return Kokoro(str(MODELS / "kokoro-v1.0.onnx"), str(MODELS / "voices-v1.0.bin"))


def offline(text):
    """Kokoro's audio, and its sample rate."""
    samples, rate = kokoro().create(text, voice="bm_george", lang="en-gb")
    return (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes(), rate


class BenedictTTS(TTSService):
    """Benedict, streamed while he's generated. Kokoro speaks on the Mac if Telnyx can't."""

    def __init__(self, http, **kwargs):
        settings = TTSSettings(model="telnyx", voice=telnyx.BENEDICT, language=Language.EN)
        super().__init__(
            push_start_frame=True, push_stop_frames=True, sample_rate=SPEAKING_RATE, settings=settings, **kwargs
        )
        self._http = http
        # Process-local only. Keep at most 32 complete short replies, under 5 MB of PCM.
        self._clips = OrderedDict()

    async def run_tts(self, text: str, context_id: str):
        logger.info(f"say    {text!r}")
        began = time.monotonic()
        if text in self._clips:
            self._clips.move_to_end(text)
            logger.info("speech cached")
            yield TTSAudioRawFrame(self._clips[text], SPEAKING_RATE, 1, context_id=context_id)
            return
        spoken = False
        for _ in range(2):  # Telnyx occasionally refuses one request and accepts the same one straight after
            try:
                clip = bytearray() if len(text) <= 64 else None
                held = b""
                async for chunk in telnyx.speech(self._http, text):
                    held += chunk
                    cut = len(held) - len(held) % 2  # whole samples only
                    if cut:
                        if not spoken:
                            logger.info(f"speech first audio in {(time.monotonic() - began) * 1000:.0f} ms")
                        spoken = True
                        if clip is not None:
                            if len(clip) + cut <= 3 * 2 * SPEAKING_RATE:
                                clip.extend(held[:cut])
                            else:
                                clip = None
                        yield TTSAudioRawFrame(held[:cut], SPEAKING_RATE, 1, context_id=context_id)
                        held = held[cut:]
                if not spoken:
                    continue  # Empty or truncated before the first complete PCM sample.
                if clip and not held:
                    self._clips[text] = bytes(clip)
                    if len(self._clips) > 32:
                        self._clips.popitem(last=False)
                return
            except httpx.HTTPError as error:
                logger.warning(f"Benedict failed: {error!r}")
                if spoken:
                    return  # half a sentence is better than repeating it in another voice
        audio, rate = await asyncio.get_running_loop().run_in_executor(KOKORO, offline, text)
        yield TTSAudioRawFrame(audio, rate, 1, context_id=context_id)
