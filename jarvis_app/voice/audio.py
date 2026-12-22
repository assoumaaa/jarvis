"""Pipecat's microphone and speaker on the Mac, through the native helper in macos/audio.

Use a speakerphone that cancels the speaker's echo in hardware, or headphones, so the microphone hears
the room and not Jarvis: then no echo rules are needed.
"""

import asyncio
import struct
import time

import numpy as np
from pipecat.frames.frames import CancelFrame, EndFrame, InputAudioRawFrame, InterruptionFrame, OutputAudioRawFrame
from pipecat.transports.base_input import BaseInputTransport
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import TransportParams

from .. import menu
from ..settings import FRAME, HEARING_RATE, SPEAKING_RATE, STATE

HELPER = STATE / "jarvis-audio"  # built from macos/audio by setup.sh
HEARTBEAT = 100  # frames between signs of life to the menu app
LEAD = 0.15  # seconds of speech the helper holds ahead of the speaker, against hiccups
PARAMS = TransportParams(
    audio_in_enabled=True,
    audio_in_sample_rate=HEARING_RATE,
    audio_out_enabled=True,
    audio_out_sample_rate=SPEAKING_RATE,
    audio_out_auto_silence=False,
)


async def helper():
    return await asyncio.create_subprocess_exec(
        *map(str, (HELPER, HEARING_RATE, FRAME, SPEAKING_RATE)),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )


class Microphone(BaseInputTransport):
    def __init__(self, process, **kwargs):
        super().__init__(PARAMS, **kwargs)
        self._process, self._reader = process, None

    async def start(self, frame):
        await super().start(frame)
        await self.set_transport_ready(frame)
        self._reader = self._reader or self.create_task(self._read(), "microphone")

    async def stop(self, frame: EndFrame):
        await super().stop(frame)
        await self.cancel_task(self._reader)

    async def cancel(self, frame: CancelFrame):
        await super().cancel(frame)
        await self.cancel_task(self._reader)

    async def _read(self):
        count = 0
        while data := await self._process.stdout.read(FRAME):  # empty when the helper stops: Jarvis restarts
            if len(data) < FRAME:
                data += await self._process.stdout.readexactly(FRAME - len(data))

            await self.push_audio_frame(InputAudioRawFrame(data, HEARING_RATE, 1))
            count += 1
            if count % HEARTBEAT == 0:
                menu.heard()


class Speaker(BaseOutputTransport):
    """Hands speech to the helper about as fast as it plays, so talking over him has little to throw away."""

    def __init__(self, process, on_level=None, **kwargs):
        super().__init__(PARAMS, **kwargs)
        self._process, self._on_level = process, on_level
        self._ends = 0.0  # when the speech already handed over will have played

    async def start(self, frame):
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, InterruptionFrame):
            self._send(b"")  # stop playing now
            self._ends = 0.0

    async def write_frame(self, frame) -> bool:
        if not isinstance(frame, OutputAudioRawFrame):
            return False

        self._send(frame.audio)
        if self._on_level:
            samples = np.frombuffer(frame.audio, dtype="<i2").astype(np.float32) / 32768
            self._on_level(min(100, round(900 * float(np.sqrt(np.mean(samples**2))))))

        now = time.monotonic()
        self._ends = max(self._ends, now) + len(frame.audio) / (2 * frame.sample_rate)
        if self._ends - now > LEAD:
            await asyncio.sleep(self._ends - now - LEAD)

        return True

    def _send(self, pcm):
        if self._process.returncode is None:
            self._process.stdin.write(struct.pack("<I", len(pcm)) + pcm)
