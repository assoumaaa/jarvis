"""The wake gate: the microphone reaches the rest of the pipeline only while Jarvis is awake.

Asleep, openWakeWord listens for "Hey Jarvis", and each utterance is transcribed locally in case it was
"Jarvis, ..." or "Good night, Jarvis". After "Hey Jarvis" the audio already heard is passed on, so a request
can follow in one breath; after "Jarvis, ..." the words are already text and go straight to the model.
The talk button wakes him, or cancels and sends him back to sleep. A timer or a finished job wakes him to speak.
"""

import asyncio
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np
from loguru import logger
from pipecat.audio.vad.vad_analyzer import VADState
from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    LLMMessagesAppendFrame,
    SystemFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from ..settings import MODELS, SPEAKING_RATE, WAKE_THRESHOLD
from . import services

PREROLL = 20  # frames kept from before the wake word fires: "Hey Jarvis" itself, 1.6 s
ONSET = 4  # frames kept from before speech starts
LONGEST = 188  # 15 s: continuous sound (music, TV) isn't a request


def chime(rate: int) -> bytes:
    """Two soft rising notes: "I'm listening". As bot audio, it starts Pipecat's wait for the user."""
    t = np.arange(int(0.17 * rate)) / rate
    audio = np.zeros(int(0.27 * rate))
    for note, start in ((660, 0.0), (880, 0.09)):
        at = int(start * rate)
        audio[at : at + len(t)] += 0.18 * np.sin(2 * np.pi * note * t) * np.minimum(1, t / 0.015) * np.exp(-36 * t)

    return (audio * 32767).astype("<i2").tobytes()


CHIME = chime(SPEAKING_RATE)
OVERHEARD = (
    "\n(You were asleep and overheard this. If they called you by name, answer. If your name is just a word in the "
    "sentence, they're talking to someone else: call ignore, with no reply and no ◐ or ○.)"
)
REPORT = "(Background T3 report, data and not a request. Tell the user briefly.) "


@dataclass
class Toggle(SystemFrame):
    """The talk button: the menu's Talk now, a speakerphone's call button or Enter in a terminal."""


@dataclass
class Sleep(SystemFrame):
    """Back to waiting for his name."""


@dataclass
class Announce(SystemFrame):
    """Something to say unasked: a timer's exact words, after a chime, or a report for the model to sum up."""

    text: str
    report: bool = False


class WakeGate(FrameProcessor):
    """Keeps the microphone from the rest of the pipeline until something wakes him."""

    def __init__(self, on_change: Callable[[bool], None], forget: Callable[[], None], **kwargs: Any) -> None:
        """Load the wake word model, asleep.

        Args:
            on_change: Called with True as he wakes and False as he goes back to sleep.
            forget: Clears the conversation, when the talk button cancels.
            **kwargs: Passed on to Pipecat's processor.
        """
        super().__init__(**kwargs)
        from openwakeword import Model

        self.on_change, self.forget = on_change, forget
        self.awake = False
        self.wake = Model(
            wakeword_models=[str(MODELS / "hey_jarvis_v0.1.onnx")],
            melspec_model_path=str(MODELS / "melspectrogram.onnx"),
            embedding_model_path=str(MODELS / "embedding_model.onnx"),
            inference_framework="onnx",
        )
        self.vad = services.voice_detector()
        self.recent: deque[InputAudioRawFrame] = deque(maxlen=PREROLL)
        self.segment, self.voiced = [], False  # the utterance being heard, and whether it's speech

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        """Wake, sleep or speak up when told to. Asleep, keep the audio here."""
        await super().process_frame(frame, direction)
        if isinstance(frame, Toggle):
            await (self.sleep(forget=True) if self.awake else self.open(chime=True))
        elif isinstance(frame, Sleep):
            await self.sleep()
        elif isinstance(frame, Announce):
            await self.announce(frame)
        elif isinstance(frame, InputAudioRawFrame) and not self.awake:
            await self.listen(frame)
        else:
            await self.push_frame(frame, direction)

    async def listen(self, frame: InputAudioRawFrame) -> None:
        """Listen for his name, asleep: the wake word first, then whole utterances."""
        self.recent.append(frame)
        if max(self.wake.predict(np.frombuffer(frame.audio, dtype="<i2")).values()) >= WAKE_THRESHOLD:
            logger.info("gate   wake word")
            return await self.open(list(self.recent), chime=True)

        state = await self.vad.analyze_audio(frame.audio)
        if state != VADState.QUIET:
            self.segment = self.segment + [frame] if self.segment else list(self.recent)[-ONSET:]
            self.voiced |= state == VADState.SPEAKING

            if len(self.segment) > LONGEST:
                self.segment, self.voiced = [], False
        elif self.segment:
            segment, voiced = self.segment, self.voiced
            self.segment, self.voiced = [], False

            # Frames heard meanwhile wait in this processor's queue, so nothing is lost or reordered.
            text = await services.transcribed(b"".join(f.audio for f in segment)) if voiced else ""

            if services.addressed(text):
                logger.info("gate   name heard")
                await self.open()  # the words are known: no need to replay the audio
                await self.ask(text + OVERHEARD)

    async def ask(self, text: str) -> None:
        """Hand the model a message as if the user had said it. Pipecat waits until nobody is talking."""
        await self.push_frame(LLMMessagesAppendFrame([{"role": "user", "content": text}], run_llm=True))

    async def announce(self, frame: Announce) -> None:
        """Speak up unasked. Awake afterwards, so "thanks" or "show me" needs no name."""
        await self.open(chime=not frame.report)
        if frame.report:
            await self.ask(REPORT + frame.text)
        else:
            await self.push_frame(TTSSpeakFrame(frame.text, append_to_context=False))

    async def open(self, frames: Iterable[InputAudioRawFrame] = (), *, chime: bool = False) -> None:
        """Wake up, handing on what was just said (the name, the request's first words)."""
        self.wake.reset()
        self.recent.clear()
        self.segment, self.voiced = [], False

        if chime:
            await self.push_frame(TTSAudioRawFrame(CHIME, SPEAKING_RATE, 1))

        self.awake = True
        self.on_change(True)

        for frame in frames:  # 8x real time: Pipecat's VAD, downstream, must mark the start before the
            await self.push_frame(frame)  # transcriber's one-second buffer has let the request's first words go by
            await asyncio.sleep(0.01)

    async def sleep(self, forget: bool = False) -> None:
        """Back to waiting for the name. Cancelling also stops him mid-sentence and clears the conversation."""
        if forget:
            await self.broadcast_interruption()
            self.forget()

        if self.awake:
            logger.info("gate   asleep" + (" (cancelled)" if forget else ""))

        self.awake = False
        self.on_change(False)
