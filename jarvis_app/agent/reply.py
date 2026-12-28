"""Only a model response without tool calls is a conversational reply."""

from pipecat.frames.frames import (
    CancelFrame,
    ErrorFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    UserTurnResponseCancelFrame,
)
from pipecat.services.base_llm_extension import BaseLLMExtension

CANCEL = (InterruptionFrame, UserTurnResponseCancelFrame, CancelFrame, ErrorFrame)


class FinalReply(BaseLLMExtension):
    """A complete sentence can arrive before the first tool token. Hold it until the stream ends.

    Filter inside the LLM, after Pipecat reads turn markers and before text reaches TTS or history.
    """

    def __init__(self):
        super().__init__()
        self.text = None

    async def process_frame(self, frame, direction):
        if isinstance(frame, CANCEL):
            self.text = None

    async def filter_function_calls(self, function_calls):
        self.text = None
        return function_calls

    async def filter_push_frame(self, frame, direction):
        if isinstance(frame, LLMFullResponseStartFrame):
            self.text = []
        elif isinstance(frame, CANCEL):
            self.text = None
        elif isinstance(frame, LLMTextFrame):
            if self.text is not None:
                self.text.append(frame)
            return []
        elif isinstance(frame, LLMFullResponseEndFrame):
            text, self.text = self.text, None
            return [*(text or []), frame]

        return [frame]
