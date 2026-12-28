"""Jarvis's voice: one Pipecat pipeline from the microphone to the speaker.

    microphone → wake gate → Transcribe → user turn → prompt → DeepSeek → NeuTTS → speaker → assistant turn

Pipecat decides when you've finished (Silero VAD, Smart Turn, then the model's ● ◐ ○ marker), handles talking
over Jarvis and notices when the conversation has gone quiet. This module wires Jarvis's own pieces into it.
"""

import asyncio
from collections.abc import Callable, Coroutine, Iterable
from typing import Any

from loguru import logger
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.frames.frames import ErrorFrame, Frame, TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    AssistantTurnStoppedMessage,
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_turn_completion import UserTurnCompletionConfig
from pipecat.turns.user_turn_strategies import FilterIncompleteUserTurnStrategies

from ..agent.prompt import Prompt, system_prompt
from ..agent.registry import Tools
from ..agent.reply import FinalReply
from ..agent.runner import Runner
from ..providers import telnyx
from ..settings import FOLLOW_UP, HEARING_RATE, HESITATION, SPEAKING_RATE, TIMEOUT, WAITS
from ..web.display import Display
from . import audio
from .services import NeuTTS, TranscribeSTT, voice_detector
from .status import Status
from .wake import Announce, Sleep, Toggle, WakeGate

REFUSED = "Telnyx is refusing my requests, sir. The account may be out of credit."
UNREACHABLE = "I couldn't reach my model, sir. Check the internet connection."


class Voice:
    """Jarvis himself: the pipeline, and what the tools and the talk button can ask of him."""

    def __init__(self, helper: asyncio.subprocess.Process, display: Display | None = None) -> None:
        """Wire the pipeline together. It starts when a runner runs `worker`, and has no tools until use().

        Args:
            helper: The running audio helper, which is the microphone and the speaker.
            display: The status page to keep up to date, if there is one.
        """
        self.loop = asyncio.get_running_loop()
        # The tools' work, held here because asyncio alone could drop a task halfway.
        self.tasks: set[asyncio.Task] = set()  # cancelled when he stops
        self.unfinished: set[asyncio.Task] = set()  # waited for when he stops
        self.context = LLMContext()
        self.runner = Runner(Tools([]), self.sleep)
        self.status = Status(display)
        # Called with True as he wakes and False as he goes back to sleep.
        self.on_wake: list[Callable[[bool], None]] = [self.status.gate]
        self.gate = WakeGate(on_change=self.woke, forget=lambda: self.context.set_messages([]))

        self.llm = OpenAILLMService(
            api_key=telnyx.key() or "missing",
            base_url=telnyx.API,
            function_call_timeout_secs=TIMEOUT,
            run_in_parallel=False,
            settings=OpenAILLMService.Settings(
                model=telnyx.MODEL,
                system_instruction=system_prompt(),
                temperature=0.2,
                max_completion_tokens=768,
                extra={
                    "reasoning_effort": "none",  # without this the model reasons silently for ~1 s first
                    "parallel_tool_calls": False,  # one a round, so the runner can cap them: it once sent ~100 at once
                },
            ),
        )
        self.llm.add_extension(FinalReply())
        tone = LocalSmartTurnAnalyzerV3(params=SmartTurnParams(stop_secs=HESITATION))
        waits = UserTurnCompletionConfig(incomplete_short_timeout=WAITS[0], incomplete_long_timeout=WAITS[1])
        user, assistant = LLMContextAggregatorPair(
            self.context,
            user_params=LLMUserAggregatorParams(
                vad_analyzer=voice_detector(),
                user_turn_strategies=FilterIncompleteUserTurnStrategies(
                    stop=[TurnAnalyzerUserTurnStopStrategy(turn_analyzer=tone)], config=waits
                ),
                user_idle_timeout=FOLLOW_UP,  # after the last word from either side, back to waiting for his name
                empty_user_turn=None,  # a cough or a sigh gets no answer
            ),
        )

        @assistant.event_handler("on_assistant_turn_stopped")
        async def replied(_: Any, message: AssistantTurnStoppedMessage) -> None:
            if message.content and not message.interrupted:
                self.runner.replied()

        @user.event_handler("on_user_turn_idle")
        async def idle(_: Any) -> None:
            await self.gate.sleep()

        pipeline = Pipeline(
            [
                audio.Microphone(helper, name="microphone"),
                self.gate,
                TranscribeSTT(),
                user,
                Prompt(on_request=self.runner.reset),
                self.llm,
                NeuTTS(),
                audio.Speaker(helper, on_level=self.status.show if display else None, name="speaker"),
                assistant,
            ]
        )
        self.worker = PipelineWorker(
            pipeline,
            params=PipelineParams(audio_in_sample_rate=HEARING_RATE, audio_out_sample_rate=SPEAKING_RATE),
            observers=[self.status],
            idle_timeout_secs=None,  # Jarvis waits all day for his name
            enable_rtvi=False,
        )
        self.worker.add_event_handler("on_pipeline_error", self.failed)

    def use(self, functions: Iterable[Callable]) -> None:
        """Give the model these tools."""
        self.runner.tools = Tools(functions)
        schemas = list(self.runner.tools.schemas())
        for schema in schemas:
            self.llm.register_function(schema.name, self.runner.call)

        self.context.set_tools(ToolsSchema(standard_tools=schemas))

    def woke(self, awake: bool) -> None:
        """Tell everything that follows whether he's awake."""
        for tell in self.on_wake:
            tell(awake)

    def background(self, work: Coroutine[Any, Any, None]) -> None:
        """Keep a tool's work running beside the conversation. It's cancelled when Jarvis stops."""

        async def run() -> None:
            with logger.catch(message="A tool's background work stopped"):
                await work

        task = self.loop.create_task(run())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def must_finish(self, work: Coroutine[Any, Any, Any]) -> asyncio.Task:
        """Start something that can't be taken back halfway. finished() waits for it."""
        task = self.loop.create_task(work)
        self.unfinished.add(task)
        task.add_done_callback(self.unfinished.discard)
        return task

    async def finished(self) -> None:
        """Wait for what must finish, as Jarvis stops: an AC press or a T3 task already on its way."""
        if self.unfinished:
            await asyncio.wait(self.unfinished)

    # What tools and the talk button can ask of him, from any thread.

    def announce(self, text: str, report: bool = False) -> None:
        """Speak up unasked: these exact words after a chime, or a report for the model to sum up."""
        self.send(Announce(text, report))

    def sleep(self) -> None:
        """Go back to waiting for his name."""
        self.send(Sleep())

    def toggle(self) -> None:
        """Wake him, or cancel what he's doing."""
        self.send(Toggle())

    def send(self, frame: Frame) -> None:
        """Put a frame in at the start of the pipeline."""
        asyncio.run_coroutine_threadsafe(self.worker.queue_frame(frame), self.loop)

    async def failed(self, worker: PipelineWorker, error: ErrorFrame) -> None:
        """Log an error, and say so when it was the model's."""
        logger.warning(f"error  {error.processor}: {error.category} {type(error.exception).__name__}")
        if error.processor is self.llm:  # always said: he goes back to sleep only after speaking
            refused = any(code in str(error.error) for code in ("401", "402", "403", "insufficient", "credit"))
            await self.worker.queue_frame(TTSSpeakFrame(REFUSED if refused else UNREACHABLE, append_to_context=False))
