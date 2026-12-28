"""The voice pieces around Pipecat: the wake gate, the status, the prompt, the speaker and his voice."""

import asyncio
import contextlib
import io
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
from pipecat.audio.vad.vad_analyzer import VADState
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    ErrorFrame,
    FunctionCallCancelFrame,
    FunctionCallResultFrame,
    FunctionCallsStartedFrame,
    InputAudioRawFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMMessagesAppendFrame,
    LLMTextFrame,
    OutputAudioRawFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
)
from pipecat.tests.utils import SleepFrame, WaitUntilFrame, run_test
from pipecat.turns.user_stop.llm_turn_completion.llm_extension import LLMTurnCompletionLLMExtension

from jarvis_app.agent import prompt, runner
from jarvis_app.agent.registry import Result, Tools
from jarvis_app.agent.reply import FinalReply
from jarvis_app.settings import FRAME, HEARING_RATE, SPEAKING_RATE
from jarvis_app.tools import ignore, standby, switchbot, tv
from jarvis_app.voice import audio, pipeline, services, wake
from jarvis_app.voice.status import Status


def frames(n=1):
    return [InputAudioRawFrame(bytes(FRAME), HEARING_RATE, 1) for _ in range(n)]


class Gate(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.changed, self.forget = Mock(), Mock()
        self.gate = wake.WakeGate(on_change=self.changed, forget=self.forget)

    async def test_nothing_passes_until_the_talk_button_which_chimes(self):
        down, _ = await run_test(self.gate, frames_to_send=[*frames(3), wake.Toggle(), SleepFrame(), *frames(2)])
        self.assertEqual([type(f) for f in down], [TTSAudioRawFrame, *[InputAudioRawFrame] * 2])
        self.changed.assert_called_once_with(True)

    async def test_the_button_again_cancels_and_forgets(self):
        self.gate.awake = True
        await run_test(self.gate, frames_to_send=[wake.Toggle()])
        self.changed.assert_called_once_with(False)
        self.forget.assert_called_once()

    async def test_a_tool_can_send_him_to_sleep_without_forgetting(self):
        self.gate.awake = True
        down, _ = await run_test(self.gate, frames_to_send=[wake.Sleep(), SleepFrame(), *frames(2)])
        self.assertEqual(down, [])
        self.forget.assert_not_called()

    async def test_a_timer_is_spoken_word_for_word_and_a_report_goes_to_the_model(self):
        down, _ = await run_test(self.gate, frames_to_send=[wake.Announce("Pasta is done.")])
        self.assertEqual([type(f) for f in down], [TTSAudioRawFrame, TTSSpeakFrame])
        self.assertEqual(down[1].text, "Pasta is done.")
        self.gate.push_frame = AsyncMock()
        await self.gate.announce(wake.Announce("Task: A. State: completed.", report=True))
        (request,) = (c.args[0] for c in self.gate.push_frame.await_args_list)  # no chime
        self.assertEqual(request.messages[0]["content"], wake.REPORT + "Task: A. State: completed.")
        self.assertTrue(request.run_llm)
        self.assertTrue(self.gate.awake)

    async def hear(self, text):
        """Two frames of speech, then silence, with `text` heard."""
        states = iter([VADState.SPEAKING, VADState.SPEAKING] + [VADState.QUIET] * 10)
        self.gate.vad.analyze_audio = AsyncMock(side_effect=lambda _: next(states))
        self.gate.push_frame = AsyncMock()
        with patch.object(services, "transcribed", AsyncMock(return_value=text)):
            for frame in frames(3):
                await self.gate.listen(frame)
        return [c.args[0] for c in self.gate.push_frame.await_args_list]

    async def test_the_name_in_an_utterance_goes_straight_to_the_model(self):
        (request,) = await self.hear("Jarvis, what time is it?")  # as text: no need to hear it twice
        self.assertIsInstance(request, LLMMessagesAppendFrame)
        self.assertEqual(request.messages, [{"role": "user", "content": "Jarvis, what time is it?" + wake.OVERHEARD}])
        self.assertTrue(request.run_llm)
        self.assertTrue(self.gate.awake)

    async def test_talk_not_meant_for_jarvis_is_ignored(self):
        self.assertEqual(await self.hear("Pass me the salt."), [])
        self.assertFalse(self.gate.awake)

    def test_the_name_is_recognised_however_its_spelled(self):
        for text in [
            "Hey Jarvis, lights off",
            "Jervis what's up",
            "Good night, Jarbes.",
            "Thanks Jarvis!",
            "Jarvis's timer",
        ]:
            self.assertTrue(services.addressed(text), text)
        for text in [
            "Travis, call me",
            "Book a hotel in Paris.",
            "My jar is empty.",
            "Buy jars of rice.",
            "Turn it up",
        ]:
            self.assertFalse(services.addressed(text), text)


class Statuses(unittest.IsolatedAsyncioTestCase):
    async def test_modes_follow_the_conversation(self):
        display, out = Mock(), io.StringIO()
        status = Status(display)
        with contextlib.redirect_stdout(out):
            status.show()
            status.gate(True)
            for frame in (LLMFullResponseStartFrame(), BotStartedSpeakingFrame(), BotStoppedSpeakingFrame()):
                await status.on_push_frame(SimpleNamespace(first_push=True, frame=frame))
            status.show(level=40)
        self.assertEqual(
            out.getvalue().split("\n")[:-1],
            [f"STATE {m}" for m in ("standby", "listening", "thinking", "speaking", "listening")],
        )
        display.update.assert_called_with("listening", 40)

    async def test_speech_does_not_end_the_tool(self):
        status = Status()

        async def emit(frame):
            await status.on_push_frame(SimpleNamespace(first_push=True, frame=frame))

        with contextlib.redirect_stdout(io.StringIO()):
            status.gate(True)
            await emit(FunctionCallsStartedFrame([SimpleNamespace(tool_call_id=i) for i in ("a", "b")]))
            await emit(BotStartedSpeakingFrame())
            self.assertEqual(status.mode, "speaking")
            await emit(BotStoppedSpeakingFrame())
            self.assertEqual(status.mode, "thinking")
            await emit(FunctionCallCancelFrame("tool", "a"))
            self.assertEqual(status.mode, "thinking")
            await emit(FunctionCallResultFrame("tool", "b", {}, "ok"))
            self.assertEqual(status.mode, "listening")

    async def test_going_to_sleep_ends_the_thinking(self):
        status = Status()
        with contextlib.redirect_stdout(io.StringIO()):
            status.gate(True)
            await status.on_push_frame(SimpleNamespace(first_push=True, frame=LLMFullResponseStartFrame()))
            status.gate(False)  # the ignore tool: no reply follows
        self.assertEqual(status.mode, "standby")


class Running(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sleep = Mock()
        self.runner = runner.Runner(None, self.sleep)
        self.context = pipeline.LLMContext()

    async def call(self, run=None, name="lamp", **arguments):
        llm, callback = Mock(push_frame=AsyncMock()), AsyncMock()
        if run is not None:
            self.runner.tools = Mock(run=run)  # an AsyncMock, as Tools.run is async
        await self.runner.call(
            SimpleNamespace(
                arguments=arguments, function_name=name, llm=llm, result_callback=callback, context=self.context
            )
        )
        llm.push_frame.assert_not_awaited()
        callback.assert_awaited_once()
        return callback.await_args

    async def test_tool_logs_exclude_arguments_and_results(self):
        with patch.object(runner.logger, "info") as log:
            await self.call(AsyncMock(return_value=Result("ok", "private result")), args=["private argument"])
        message = log.call_args.args[0]
        self.assertIn("lamp", message)
        self.assertNotIn("private", message)

    async def test_ac_and_tv_run_once_each_and_only_return_facts(self):
        self.runner.tools = Tools([switchbot.create(Mock(must_finish=asyncio.create_task)), tv.tv])
        with (
            patch.object(switchbot.PowerButton, "_press", return_value=Result("sent", "AC toggle sent once.")) as click,
            patch.object(tv.store, "load", return_value={"token": "fake"}),
            patch.object(tv.samsung, "locate", return_value="on"),
            patch.object(tv.samsung, "power_off") as off,
        ):
            first = await self.call(name="switchbot")
            duplicate = await self.call(name="switchbot")
            last = await self.call(name="tv", action="off")
            click.assert_called_once()
            off.assert_called_once()
            self.assertEqual(first.kwargs, {})
            self.assertIn("sent once", first.args[0]["detail"])
            self.assertIn("Duplicate", duplicate.args[0]["detail"])
            self.assertEqual(last.kwargs, {})
            self.assertEqual(last.args[0], {"status": "sent", "detail": "TV power-off command sent."})
            self.runner.reset()
            await self.call(name="switchbot")
            self.assertEqual(click.call_count, 2)

    async def test_only_ignore_suppresses_the_model(self):
        self.runner.tools = Tools([ignore.ignore, standby.standby])
        result = await self.call(name="standby")
        self.assertEqual(result.kwargs, {})
        self.sleep.assert_not_called()
        self.runner.replied()
        self.runner.replied()
        self.sleep.assert_called_once()
        self.runner.reset()
        result = await self.call(name="ignore")
        self.assertFalse(result.kwargs["properties"].run_llm)
        self.assertEqual(self.sleep.call_count, 2)

    async def test_playback_only_sleeps_if_it_was_the_last_action(self):
        play = AsyncMock(return_value=Result("ok", "Play", standby="after_reply"))
        await self.call(play, name="spotify")
        await self.call(AsyncMock(return_value=Result("needs_input", "Missing lamp")))
        self.runner.replied()
        self.sleep.assert_not_called()
        self.runner.reset()
        await self.call(play, name="spotify")
        self.sleep.assert_not_called()
        self.runner.replied()
        self.sleep.assert_called_once()

    async def test_talking_over_jarvis_stops_a_tool_where_it_waits(self):
        waiting, send = asyncio.Event(), Mock()

        async def slow() -> Result:
            waiting.set()
            await asyncio.sleep(5)
            send()
            return Result("ok", "Sent.")

        self.runner.tools = Tools([slow])
        task = asyncio.create_task(self.call(name="slow"))
        await asyncio.wait_for(waiting.wait(), 5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        send.assert_not_called()

    async def test_steps_share_one_time_limit(self):
        done = []

        async def slow() -> Result:
            for step in range(100):
                async with asyncio.timeout(1):  # each is quick enough by itself
                    await asyncio.sleep(0.03)
                done.append(step)
            return Result("ok", "Done.")

        self.runner.tools = Tools([slow])
        with patch.object(runner, "TIMEOUT", 1.1):  # a second less for the tool
            result = await self.call(name="slow")
        self.assertEqual(result.args[0]["status"], "unknown")
        self.assertIn("Do not retry", result.args[0]["detail"])
        self.assertLess(len(done), 10)

    async def test_a_tool_can_be_plain_or_async(self):
        def plain(sides: int) -> Result:
            return Result("data", f"{sides}")

        async def waits(sides: int) -> Result:
            return Result("data", f"{sides}")

        async def wrong():
            return "a string"

        tools = Tools([plain, waits, wrong])
        for name in ("plain", "waits"):
            self.assertEqual((await tools.run(name, {"sides": 6})).detail, "6")
            self.assertIn("Invalid", (await tools.run(name, {"sides": "6"})).detail)
        with self.assertRaises(TypeError):
            await tools.run("wrong", {})

    async def test_limit_allows_a_summary_but_stops_additional_calls(self):
        run = AsyncMock(return_value=Result("data", "Query result"))
        choice = self.context.tool_choice
        for _ in range(runner.CALLS):
            result = await self.call(run)
            self.assertEqual(result.kwargs, {})
        self.assertEqual(self.context.tool_choice, "none")
        result = await self.call(run)
        self.assertEqual(run.call_count, runner.CALLS)
        self.assertFalse(result.kwargs["properties"].run_llm)
        self.runner.reset()
        self.assertEqual(self.context.tool_choice, choice)

    async def test_errors_go_to_the_model_and_uncertain_actions_are_not_retried(self):
        for error in (TimeoutError(), AttributeError("no such lamp")):
            self.runner.reset()
            run = AsyncMock(side_effect=error)
            result = await self.call(run)
            self.assertEqual(result.args[0]["status"], "unknown")
            self.assertEqual(result.kwargs, {})
            await self.call(run)
            run.assert_called_once()


class Replies(unittest.IsolatedAsyncioTestCase):
    async def test_interrupted_and_failed_text_is_discarded(self):
        reply = FinalReply()
        for event in (InterruptionFrame(), ErrorFrame("network")):
            await reply.filter_push_frame(LLMFullResponseStartFrame(), None)
            self.assertEqual(await reply.filter_push_frame(LLMTextFrame("Premature."), None), [])
            if isinstance(event, InterruptionFrame):
                await reply.process_frame(event, None)
            else:
                await reply.filter_push_frame(event, None)
            end = LLMFullResponseEndFrame()
            self.assertEqual(await reply.filter_push_frame(end, None), [end])

    async def test_goodnight_only_the_final_model_reply_reaches_tts(self):
        # Real streamed completion handling, tool dispatch, context aggregation and TTS sentence splitting.
        context = pipeline.LLMContext([{"role": "user", "content": "Good night."}])
        _, assistant = pipeline.LLMContextAggregatorPair(context)
        llm = pipeline.OpenAILLMService(api_key="test", run_in_parallel=False)
        llm.add_extension(LLMTurnCompletionLLMExtension())
        llm.add_extension(FinalReply())
        change = Mock()

        def lamp(lamp: str, power: str) -> Result:
            change(lamp, power)
            return Result("ok", "All lights off.")

        tools = Tools([lamp, standby.standby])
        sleep = Mock()
        actions = runner.Runner(tools, sleep)
        for name in tools.functions:
            llm.register_function(name, actions.call)

        @assistant.event_handler("on_assistant_turn_stopped")
        async def replied(_, message):
            if message.content and not message.interrupted:
                actions.replied()

        context.set_tools(pipeline.ToolsSchema(standard_tools=list(tools.schemas())))
        call = SimpleNamespace(
            index=0, id="one", function=SimpleNamespace(name="lamp", arguments='{"lamp":"all","power":"off"}')
        )

        async def stream(*parts):
            for part in parts:
                delta = (
                    SimpleNamespace(content=part, tool_calls=None)
                    if isinstance(part, str)
                    else SimpleNamespace(tool_calls=[part])
                )
                yield SimpleNamespace(usage=None, model=None, choices=[SimpleNamespace(delta=delta)])

        llm.get_chat_completions = AsyncMock(
            side_effect=[
                stream("● Lights are off.", " Good night.", call),
                stream(
                    "● Goodbye.",
                    SimpleNamespace(index=0, id="two", function=SimpleNamespace(name="standby", arguments="{}")),
                ),
                stream("● Good ", "night."),
            ]
        )
        with patch.object(services, "speak", return_value=bytes(4800)) as speak:
            await run_test(
                pipeline.Pipeline([llm, services.NeuTTS(), assistant]),
                frames_to_send=[LLMContextFrame(context), WaitUntilFrame(lambda: sleep.called)],
            )
        change.assert_called_once_with("all", "off")
        speak.assert_called_once_with("Good night.")
        sleep.assert_called_once()
        self.assertEqual(llm.get_chat_completions.await_count, 3)
        self.assertNotIn("Lights are off.", str(context.get_messages()))
        self.assertIn("All lights off.", str(context.get_messages()))
        self.assertNotIn("Goodbye.", str(context.get_messages()))


class Interrupting(unittest.IsolatedAsyncioTestCase):
    async def test_pipecat_stops_one_tool_before_it_starts_the_next(self):
        # Why the tools need no locks: with run_in_parallel=False, none overlap, even when talked over.
        context, events = pipeline.LLMContext([{"role": "user", "content": "TV off."}]), []

        async def tool() -> Result:
            events.append("starts")
            try:
                await asyncio.sleep(0.05 if len(events) > 1 else 5)
                events.append("ends")
            finally:
                await asyncio.sleep(0.05)  # as closing a connection takes
                events.append("cleaned up")
            return Result("data", "Done.")

        async def stream():
            call = SimpleNamespace(index=0, id=f"{len(events)}", function=SimpleNamespace(name="tool", arguments="{}"))
            yield SimpleNamespace(
                usage=None, model=None, choices=[SimpleNamespace(delta=SimpleNamespace(tool_calls=[call]))]
            )

        llm = pipeline.OpenAILLMService(api_key="test", run_in_parallel=False)
        llm.register_function("tool", runner.Runner(Tools([tool]), Mock()).call)
        llm.get_chat_completions = AsyncMock(side_effect=lambda *_: stream())
        await run_test(
            llm,
            frames_to_send=[
                LLMContextFrame(context),
                WaitUntilFrame(lambda: events == ["starts"]),
                InterruptionFrame(),
                LLMContextFrame(context),
                WaitUntilFrame(lambda: len(events) == 5),
            ],
        )
        self.assertEqual(events, ["starts", "cleaned up", "starts", "ends", "cleaned up"])


class Prompt(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now, self.requested = 1000.0, Mock()
        self.prompt = prompt.Prompt(self.requested, clock=lambda: self.now)

    def context(self, messages):
        return SimpleNamespace(get_messages=lambda: messages, set_messages=Mock())

    async def test_a_new_request_is_told_apart_from_the_round_after_a_tool(self):
        with patch.object(prompt, "system_prompt", return_value="Be brief."):
            for role, count in (("user", 1), ("tool", 1)):
                context = self.context([{"role": role, "content": "Lights on"}])
                await run_test(self.prompt, frames_to_send=[LLMContextFrame(context)])
                self.assertEqual(self.requested.call_count, count)

    def test_memory_expires_but_the_new_request_stays(self):
        old = [{"role": "user", "content": "6 x 7?"}, {"role": "assistant", "content": "● 42."}]
        self.prompt.refresh(self.context(old))
        self.now += prompt.MEMORY
        context = self.context([*old, {"role": "user", "content": "What's the time?"}])
        self.prompt.refresh(context)
        context.set_messages.assert_called_once_with([{"role": "user", "content": "What's the time?"}])

    def test_history_is_cut_at_a_request(self):
        turn = [{"role": "user"}, {"role": "assistant", "tool_calls": []}, {"role": "tool"}]
        context = self.context(turn * 10)
        self.prompt.refresh(context)
        kept = context.set_messages.call_args.args[0]
        self.assertLessEqual(len(kept), prompt.KEEP)
        self.assertEqual(kept[0]["role"], "user")


class Speaker(unittest.IsolatedAsyncioTestCase):
    async def test_speech_goes_to_the_helper_and_talking_over_him_stops_it(self):
        helper = SimpleNamespace(returncode=None, stdin=Mock())
        levels = []
        speaker = audio.Speaker(helper, on_level=levels.append)
        self.assertTrue(await speaker.write_frame(OutputAudioRawFrame(b"\0\x40" * 4, SPEAKING_RATE, 1)))
        self.assertFalse(await speaker.write_frame(BotStoppedSpeakingFrame()))
        with patch.object(audio.BaseOutputTransport, "process_frame", AsyncMock()):
            await speaker.process_frame(InterruptionFrame(), None)
        sent = [c.args[0] for c in helper.stdin.write.call_args_list]
        self.assertEqual(sent, [struct.pack("<I", 8) + b"\0\x40" * 4, struct.pack("<I", 0)])
        self.assertEqual(levels, [100])


class Speech(unittest.IsolatedAsyncioTestCase):
    async def say(self, infer):
        with patch.object(services, "voice", return_value=Mock(infer=infer)):
            return [frame async for frame in services.NeuTTS().run_tts("Evening, sir.", "context")]

    async def test_a_sentence_is_louder_but_never_clips(self):
        (frame,) = await self.say(Mock(return_value=np.array([0, 0.25, -1], np.float32)))
        quiet, half, full = struct.unpack("<3h", frame.audio)
        self.assertEqual((quiet, frame.context_id), (0, "context"))
        self.assertGreater(half, 0.25 * 32767)
        self.assertGreater(full, -32767)

    async def test_nothing_to_pronounce_is_a_moment_of_silence(self):  # speech ending is what sends him to sleep
        (frame,) = await self.say(Mock(side_effect=ValueError("nothing to say")))
        self.assertFalse(any(frame.audio))


class Background(unittest.IsolatedAsyncioTestCase):
    async def test_work_is_held_until_it_ends(self):
        voice, go = Mock(loop=asyncio.get_running_loop(), tasks=set()), asyncio.Event()
        pipeline.Voice.background(voice, go.wait())
        (task,) = voice.tasks  # asyncio itself could forget it
        go.set()
        await task
        await asyncio.sleep(0)
        self.assertEqual(voice.tasks, set())

    async def test_stopping_waits_for_what_must_finish(self):
        voice, done = Mock(loop=asyncio.get_running_loop(), unfinished=set()), []

        async def press():
            await asyncio.sleep(0.02)
            done.append("pressed")

        pipeline.Voice.must_finish(voice, press())
        await pipeline.Voice.finished(voice)
        self.assertEqual((done, voice.unfinished), (["pressed"], set()))
        await pipeline.Voice.finished(voice)  # nothing left to wait for

    async def test_its_failure_is_logged(self):
        async def broken():
            raise RuntimeError("no")

        voice, logged = Mock(loop=asyncio.get_running_loop(), tasks=set()), []
        sink = pipeline.logger.add(logged.append)
        self.addCleanup(pipeline.logger.remove, sink)
        pipeline.Voice.background(voice, broken())
        await asyncio.wait(voice.tasks)
        self.assertIn("background work stopped", logged[0])


class Failing(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_models_failures_are_spoken_and_every_one_is(self):
        voice = Mock(worker=Mock(queue_frame=AsyncMock()))
        for processor, error in ((Mock(), "401"), (voice.llm, "401"), (voice.llm, "timeout"), (voice.llm, "timeout")):
            await pipeline.Voice.failed(
                voice, None, SimpleNamespace(processor=processor, category="", exception=None, error=error)
            )
        said = [call.args[0].text for call in voice.worker.queue_frame.await_args_list]
        self.assertEqual(said, [pipeline.REFUSED, pipeline.UNREACHABLE, pipeline.UNREACHABLE])


if __name__ == "__main__":
    unittest.main()
