"""Only a model response without tool calls is a conversational reply."""

from collections.abc import Sequence

from pipecat.frames.frames import (
    CancelFrame,
    ErrorFrame,
    Frame,
    FunctionCallFromLLM,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    UserTurnResponseCancelFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.base_llm_extension import BaseLLMExtension

CANCEL = (InterruptionFrame, UserTurnResponseCancelFrame, CancelFrame, ErrorFrame)


class FinalReply(BaseLLMExtension):
    """A complete sentence can arrive before the first tool token. Hold it until the stream ends.

    Filter inside the LLM, after Pipecat reads turn markers and before text reaches TTS or history.
    """

    def __init__(self) -> None:
        """Start with nothing held."""
        super().__init__()
        self.text: list[LLMTextFrame] | None = None  # None drops what's left of a response

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        """Drop the reply when the user talks over him or something fails."""
        if isinstance(frame, CANCEL):
            self.text = None

    async def filter_function_calls(
        self, function_calls: Sequence[FunctionCallFromLLM]
    ) -> Sequence[FunctionCallFromLLM]:
        """Drop the text around a tool call. The call itself goes ahead."""
        self.text = None
        return function_calls

    async def filter_push_frame(self, frame: Frame, direction: FrameDirection) -> list[Frame]:
        """Hold text as it streams, and let it go when the response ends."""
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
