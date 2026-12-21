"""Runs the model's tool calls: speaks a few words while a tool works, and stops a request that needs too many."""

import asyncio

from loguru import logger
from pipecat.frames.frames import FunctionCallResultProperties, TTSSpeakFrame
from pipecat.services.llm_service import FunctionCallParams

CALLS = 8  # per request, one a round: a runaway loop costs Telnyx credit
TOO_MANY = "I've stopped there, sir. That was taking too many steps."
NO_REPLY = FunctionCallResultProperties(run_llm=False)  # the model doesn't run again for this request


class Runner:
    def __init__(self, tools):
        self.tools = tools
        self.reset()

    def reset(self):
        """A new request."""
        self.calls, self.said = 0, ""

    async def call(self, params: FunctionCallParams):
        name, args = params.function_name, dict(params.arguments or {})
        say = str(args.pop("say", "")).strip()
        self.calls += 1
        if self.calls > CALLS:
            logger.warning(f"tool   stopped after {CALLS} calls")
            await self.speak(params.llm, TOO_MANY)
            return await params.result_callback("Stopped: too many steps.", properties=NO_REPLY)
        if say and say != self.said:  # once: a retry often brings the same words
            self.said = say
            await self.speak(params.llm, say)
        try:  # in a thread: if the user talks over him or it times out, the action still finishes
            result = await asyncio.to_thread(self.tools.run, name, args)
        except Exception as error:  # whatever went wrong, the model should know and say so
            result = f"Tool error: {error!r}"[:300]
        logger.info(f"tool   {name} {args} -> {(result or '')[:100]!r}")
        if result is None:
            return await params.result_callback("Done, in silence.", properties=NO_REPLY)
        await params.result_callback(result[:4000])

    async def speak(self, llm, text):
        """Kept out of the history: after a tool result, the model took a message of its own as one to continue,
        and spoke raw tool-call markup."""
        await llm.push_frame(TTSSpeakFrame(text, append_to_context=False))
