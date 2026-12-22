"""The voice pieces around Pipecat: the wake gate, the status, the prompt, the speaker and Benedict."""

import asyncio
import contextlib
import io
import struct
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from pipecat.audio.vad.vad_analyzer import VADState
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    FunctionCallCancelFrame,
    FunctionCallResultFrame,
    FunctionCallsStartedFrame,
    InputAudioRawFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseStartFrame,
    LLMMessagesAppendFrame,
    LLMTextFrame,
    OutputAudioRawFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    TTSStartedFrame,
)
from pipecat.tests.utils import SleepFrame, run_test

from jarvis_app.agent import deadline, prompt, runner
from jarvis_app.agent.registry import Tools
from jarvis_app.settings import FRAME, HEARING_RATE, SPEAKING_RATE
from jarvis_app.tools import switchbot, tv
from jarvis_app.voice import audio, services, wake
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
        for text in ["Hey Jarvis, lights off", "Jervis what's up", "Good night, Jarbes.", "Thanks Jarvis!"]:
            self.assertTrue(services.addressed(text), text)
        for text in ["I saw Travis Scott yesterday", "Turn it up"]:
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

    async def test_acknowledgment_does_not_end_the_tool(self):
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
    async def call(self, run, **arguments):
        llm, callback = Mock(push_frame=AsyncMock()), AsyncMock()
        self.runner.tools = Mock(run=run)
        await self.runner.call(
            SimpleNamespace(arguments=arguments, function_name="lamp", llm=llm, result_callback=callback)
        )
        return [c.args[0].text for c in llm.push_frame.await_args_list], callback.await_args

    def setUp(self):
        self.runner = runner.Runner(None)

    async def test_tool_logs_exclude_arguments_and_results(self):
        with patch.object(runner.logger, "info") as log:
            await self.call(Mock(return_value="private result"), args=["private argument"])
        message = log.call_args.args[0]
        self.assertIn("lamp", message)
        self.assertNotIn("private", message)

    async def test_one_ack_across_calls_while_waiting_for_the_model(self):
        llm = Mock(push_frame=AsyncMock())
        self.runner.tools = Mock(run=Mock(return_value="Result"))
        params = SimpleNamespace(arguments={}, function_name="browser", llm=llm, result_callback=AsyncMock())
        with patch.object(runner, "ACK_DELAY", 0.02):
            await self.runner.call(params)
            await self.runner.call(params)
            await asyncio.sleep(0.05)
        llm.push_frame.assert_awaited_once()
        self.assertEqual(llm.push_frame.await_args.args[0].text, "One moment.")

    async def test_cancel_ack_on_answer_or_interruption(self):
        status = Status(cancel_ack=self.runner.cancel_ack)
        for frame in (TTSStartedFrame(), InterruptionFrame()):
            self.runner.reset()
            await self.call(Mock(return_value="Result"))
            task = self.runner.pending
            with contextlib.redirect_stdout(io.StringIO()):
                await status.on_push_frame(SimpleNamespace(first_push=True, frame=frame))
            await asyncio.sleep(0)
            self.assertTrue(task.cancelled())

    async def test_slow_tool_gets_one_ack_and_one_direct_reply(self):
        async def slow_tool(*args):
            await asyncio.sleep(0.02)
            return runner.Receipt("accepted", "Click sent.")

        with patch.object(runner, "ACK_DELAY", 0), patch.object(asyncio, "to_thread", slow_tool):
            spoken, result = await self.call(Mock())
        self.assertEqual(spoken, ["One moment.", "Click sent."])
        self.assertFalse(result.kwargs["properties"].run_llm)

    async def test_ac_and_tv_use_one_call_each_and_one_confirmation(self):
        self.runner.tools = Tools([switchbot.switchbot, tv.tv])
        llm = Mock(push_frame=AsyncMock())

        async def run(name, **args):
            callback = AsyncMock()
            await self.runner.call(
                SimpleNamespace(function_name=name, arguments=args, llm=llm, result_callback=callback)
            )
            return callback.await_args

        with (
            patch.object(switchbot, "_press") as click,
            patch.object(tv.store, "load", return_value={"token": "fake"}),
            patch.object(tv.samsung, "locate", return_value="on"),
            patch.object(tv.samsung, "power_off") as off,
        ):
            first = await run("switchbot", more_actions=True)
            self.assertEqual(first.kwargs, {})
            llm.push_frame.assert_not_awaited()
            await run("switchbot", more_actions=True)  # an accidental repeat
            last = await run("tv", action="off")
            click.assert_called_once()
            off.assert_called_once()
            self.assertFalse(last.kwargs["properties"].run_llm)
            llm.push_frame.assert_awaited_once()
            self.assertEqual(llm.push_frame.await_args.args[0].text, "Click sent. TV power-off command sent.")
            self.runner.reset()
            await run("switchbot")
            self.assertEqual(click.call_count, 2)

    async def test_model_time_counts_toward_ack_but_a_token_is_not_speech(self):
        self.runner.requested -= runner.ACK_DELAY
        llm = Mock(push_frame=AsyncMock())
        self.runner.tools = Mock(run=Mock(return_value="A result"))
        status = Status(cancel_ack=self.runner.cancel_ack)
        await self.runner.call(
            SimpleNamespace(arguments={}, function_name="test", llm=llm, result_callback=AsyncMock())
        )
        await status.on_push_frame(SimpleNamespace(first_push=True, frame=LLMTextFrame("The")))
        await asyncio.sleep(0.01)
        llm.push_frame.assert_awaited_once()

    async def test_expired_worker_cannot_start_another_operation(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        send = Mock()

        def worker(*args):
            entered.set()
            try:
                release.wait(2)
                send(timeout=deadline.remaining(15))
            except TimeoutError:
                pass
            finally:
                finished.set()

        task = asyncio.create_task(self.call(worker))
        self.assertTrue(await asyncio.to_thread(entered.wait, 1))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        release.set()
        self.assertTrue(await asyncio.to_thread(finished.wait, 1))
        send.assert_not_called()

    def test_substeps_share_one_deadline(self):
        with patch.object(deadline, "time") as clock:
            clock.monotonic.return_value = 100
            with deadline.tool_budget():
                self.assertLess(deadline.remaining(60), deadline.TIMEOUT)
                clock.monotonic.return_value += deadline.TIMEOUT - 3
                self.assertEqual(deadline.remaining(15), 2)
                clock.monotonic.return_value += 3
                with self.assertRaises(TimeoutError):
                    deadline.remaining(15)
            self.assertEqual(deadline.remaining(15), 15)

    async def test_a_model_that_keeps_calling_tools_is_stopped(self):
        run, spoken = Mock(return_value="Done."), []
        for _ in range(runner.CALLS + 1):
            words, result = await self.call(run, lamp="all", say="On it, sir.")
            spoken += words
        self.assertEqual(run.call_count, runner.CALLS)
        self.assertFalse(result.kwargs["properties"].run_llm)  # the model doesn't run again
        self.assertEqual(spoken, ["On it, sir.", runner.TOO_MANY])  # the same words only once
        self.runner.reset()  # a new request
        self.assertEqual((await self.call(run, say="On it, sir."))[0], ["On it, sir."])

    async def test_submission_acknowledged_once_without_another_model_turn(self):
        self.runner.tools = Mock(run=Mock(return_value=runner.Receipt("Thread abc", "Sent to T3.")))
        self.runner.tools.allows_say.return_value = False
        llm, callback = Mock(push_frame=AsyncMock()), AsyncMock()
        await self.runner.call(
            SimpleNamespace(
                arguments={"say": "Checking your tabs."}, function_name="t3", llm=llm, result_callback=callback
            )
        )
        self.assertEqual([c.args[0].text for c in llm.push_frame.await_args_list], ["Sent to T3."])
        callback.assert_awaited_once_with("Thread abc", properties=runner.NO_REPLY)

    async def test_a_failing_tool_is_reported_and_a_silent_one_ends_it(self):
        _, result = await self.call(Mock(side_effect=AttributeError("no such lamp")))
        self.assertIn("no such lamp", result.args[0])
        self.assertEqual(result.kwargs, {})
        _, result = await self.call(Mock(return_value=None))
        self.assertFalse(result.kwargs["properties"].run_llm)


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


class Benedict(unittest.IsolatedAsyncioTestCase):
    async def say(self, speech):
        tts = services.BenedictTTS(http=None)
        with (
            patch.object(services.telnyx, "speech", speech),
            patch.object(services, "offline", return_value=(b"kokoro", 24000)),
        ):
            return [frame.audio async for frame in tts.run_tts("Evening, sir.", "context")]

    async def test_reuse_only_complete_audio_with_the_current_context(self):
        attempts = []

        async def speech(http, text):
            attempts.append(text)
            yield b"ab"
            if len(attempts) == 1:
                raise httpx.ReadError("interrupted")
            yield b"cd"

        tts = services.BenedictTTS(http=None)
        with patch.object(services.telnyx, "speech", speech):
            for context, expected in (("first", b"ab"), ("second", b"abcd"), ("third", b"abcd")):
                frames = [frame async for frame in tts.run_tts("Click sent.", context)]
                self.assertEqual(b"".join(f.audio for f in frames), expected)
                self.assertTrue(all(f.context_id == context for f in frames))
        self.assertEqual(len(attempts), 2)

    async def test_empty_or_short_stream_retries_then_uses_local_voice(self):
        chunks = iter([b"", b"ab", b"z", b""])

        async def speech(http, text):
            yield next(chunks)

        self.assertEqual(await self.say(speech), [b"ab"])
        self.assertEqual(await self.say(speech), [b"kokoro"])

    async def test_odd_chunks_are_joined_into_whole_samples(self):
        async def speech(http, text):
            for chunk in (b"\1\2\3", b"\4\5", b"\6"):
                yield chunk

        self.assertEqual(await self.say(speech), [b"\1\2", b"\3\4", b"\5\6"])

    async def test_one_refusal_is_retried_and_two_fall_back_to_kokoro(self):
        attempts = []

        async def speech(http, text):
            attempts.append(text)
            if len(attempts) < 3:
                raise httpx.HTTPStatusError("403", request=None, response=None)
            yield b"\1\2"

        self.assertEqual(await self.say(speech), [b"kokoro"])
        self.assertEqual(await self.say(speech), [b"\1\2"])


if __name__ == "__main__":
    unittest.main()
