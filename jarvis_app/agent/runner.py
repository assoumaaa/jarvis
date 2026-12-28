"""Run tools within one request. The model decides what to do next and writes the only reply."""

import asyncio
import time
from subprocess import TimeoutExpired

from loguru import logger
from pipecat.frames.frames import FunctionCallResultProperties
from pipecat.services.llm_service import FunctionCallParams

from .deadline import tool_budget
from .registry import Result

CALLS = 8
NO_REPLY = FunctionCallResultProperties(run_llm=False)


class Runner:
    def __init__(self, tools, sleep):
        self.tools = tools
        self.sleep = sleep
        self.limited = None
        self.reset()

    def reset(self):
        if self.limited is not None:
            context, choice = self.limited
            context.set_tool_choice(choice)
            self.limited = None

        self.calls = 0
        self.completed = []
        self.sleep_after_reply = False

    def replied(self):
        if self.sleep_after_reply:
            self.sleep_after_reply = False
            self.sleep()

    async def call(self, params: FunctionCallParams):
        name, args = params.function_name, dict(params.arguments or {})
        self.calls += 1
        if self.calls > CALLS:  # a provider ignored tool_choice="none"
            logger.warning(f"tool   stopped after {CALLS} calls")
            return await params.result_callback(Result("error", "Tool limit reached.").for_model(), properties=NO_REPLY)

        if self.calls == CALLS:
            # Give the model a last round to summarize, with no more actions.
            self.limited = params.context, params.context.tool_choice
            params.context.set_tool_choice("none")

        if (name, args) in self.completed:
            return await params.result_callback(
                Result("error", "Duplicate skipped. Use the earlier result.").for_model()
            )

        started = time.monotonic()
        try:
            with tool_budget():
                result = await asyncio.to_thread(self.tools.run, name, args)
        except (TimeoutError, TimeoutExpired):
            result = Result("unknown", "Timed out. Do not retry automatically.")
        except Exception as error:
            logger.warning(f"tool   {name} failed: {type(error).__name__}")
            result = Result("unknown", f"Tool error: {error!r}"[:300])

        elapsed = (time.monotonic() - started) * 1000
        logger.info(f"tool   {name} {elapsed:.0f} ms ({result.status})")
        if result.status != "data":  # queries may need fresh data after another action
            self.completed.append((name, args))

        if result.standby == "silent":
            self.sleep_after_reply = False
            self.sleep()
            return await params.result_callback(result.for_model(), properties=NO_REPLY)

        self.sleep_after_reply = result.standby == "after_reply"
        await params.result_callback(result.for_model())
