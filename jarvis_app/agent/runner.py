"""Runs the model's tool calls: speaks a few words while a tool works, and stops a request that needs too many."""

import asyncio
import time
from subprocess import TimeoutExpired

from loguru import logger
from pipecat.frames.frames import FunctionCallResultProperties, TTSSpeakFrame
from pipecat.services.llm_service import FunctionCallParams

from .deadline import tool_budget
from .registry import Receipt

ACK_DELAY = 1.0
CALLS = 8  # per request, one a round: a runaway loop costs Telnyx credit
TOO_MANY = "I've stopped there, sir. That was taking too many steps."
NO_REPLY = FunctionCallResultProperties(run_llm=False)  # the model doesn't run again for this request


class Runner:
    def __init__(self, tools):
        self.tools = tools
        self.pending = None
        self.reset()

    def reset(self):
        """A new request."""
        self.cancel_ack()
        self.calls, self.said = 0, ""
        self.requested = time.monotonic()
        self.completed = []
        self.replies = []

    def cancel_ack(self):
        if self.pending is not None:
            self.pending.cancel()
            self.pending = None

    async def acknowledge(self, llm):
        # One deadline across the tool, subsequent calls and the model's final reply.
        await asyncio.sleep(max(0, self.requested + ACK_DELAY - time.monotonic()))
        self.pending = None
        self.said = "One moment."
        await self.speak(llm, self.said)

    async def call(self, params: FunctionCallParams):
        name, args = params.function_name, dict(params.arguments or {})
        say = str(args.pop("say", "")).strip()
        more = args.pop("more_actions", False) is True
        self.calls += 1

        if self.calls > CALLS:
            logger.warning(f"tool   stopped after {CALLS} calls")
            await self.speak(params.llm, TOO_MANY)
            return await params.result_callback("Stopped: too many steps.", properties=NO_REPLY)

        if (name, args) in self.completed:
            return await params.result_callback("Already handled. Do not repeat this action.")

        if say and not self.said and self.tools.allows_say(name):
            self.said = say
            await self.speak(params.llm, say)
        elif self.calls == 1 and self.tools.can_acknowledge(name):
            self.pending = asyncio.create_task(self.acknowledge(params.llm))

        started = time.monotonic()
        try:
            with tool_budget():
                result = await asyncio.to_thread(self.tools.run, name, args)
        except (TimeoutError, TimeoutExpired):
            result = Receipt("Timed out. Do not retry automatically.", "I couldn't confirm the result.")
        except asyncio.CancelledError:
            self.cancel_ack()
            raise
        except Exception as error:  # whatever went wrong, the model should know and say so
            logger.warning(f"tool   {name} failed: {type(error).__name__}")
            result = f"Tool error: {error!r}"[:300]

        elapsed = (time.monotonic() - started) * 1000
        logger.info(f"tool   {name} {elapsed:.0f} ms ({type(result).__name__})")
        if isinstance(result, Receipt):
            self.completed.append((name, args))
            self.replies.append(result.spoken)
            if more:
                return await params.result_callback(result.context)

            await self.speak(params.llm, " ".join(self.replies))
            if result.then:
                result.then()

            return await params.result_callback(result.context, properties=NO_REPLY)

        if result is None:
            self.cancel_ack()
            return await params.result_callback("Done, in silence.", properties=NO_REPLY)

        await params.result_callback(result[:4000])

    async def speak(self, llm, text):
        """Kept out of the history: after a tool result, the model took a message of its own as one to continue,
        and spoke raw tool-call markup."""
        self.cancel_ack()
        await llm.push_frame(TTSSpeakFrame(text, append_to_context=False))
