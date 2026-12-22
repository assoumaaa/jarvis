"""What Jarvis is doing, for the menu bar and the status display: standby, listening, thinking or speaking."""

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    CancelFrame,
    EndFrame,
    ErrorFrame,
    FunctionCallCancelFrame,
    FunctionCallResultFrame,
    FunctionCallsStartedFrame,
    InterruptionFrame,
    LLMFullResponseStartFrame,
    LLMMarkerFrame,
    TTSSpeakFrame,
    TTSStartedFrame,
    UserStartedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.turns.user_turn_completion import USER_TURN_COMPLETE_MARKER

from .. import menu

# An incomplete-turn marker, an interruption, or a failure ends the wait.
DONE_THINKING = (UserStartedSpeakingFrame, InterruptionFrame, LLMMarkerFrame, ErrorFrame)


class Status(BaseObserver):
    def __init__(self, display=None, cancel_ack=None, **kwargs):
        super().__init__(**kwargs)
        self.display = display
        self.cancel_ack = cancel_ack
        self.awake = self.thinking = self.speaking = False
        self.active_calls = set()
        self.mode = None

    async def on_push_frame(self, data: FramePushed):
        frame = data.frame
        if not data.first_push:
            return

        stopped = isinstance(frame, DONE_THINKING) and getattr(frame, "marker", None) != USER_TURN_COMPLETE_MARKER
        # A first text token can be a long way from a speakable sentence.
        if self.cancel_ack and (
            isinstance(frame, (TTSStartedFrame, TTSSpeakFrame, BotStartedSpeakingFrame, CancelFrame, EndFrame))
            or stopped
        ):
            self.cancel_ack()

        if isinstance(frame, FunctionCallsStartedFrame):
            self.active_calls.update(call.tool_call_id for call in frame.function_calls)
            self.thinking = False
        elif isinstance(frame, (FunctionCallResultFrame, FunctionCallCancelFrame)):
            self.active_calls.discard(frame.tool_call_id)
        elif isinstance(frame, LLMFullResponseStartFrame):
            self.thinking = True
        elif stopped or isinstance(frame, (CancelFrame, EndFrame)):
            self.active_calls.clear()
            self.thinking = False
        elif isinstance(frame, (BotStartedSpeakingFrame, BotStoppedSpeakingFrame)):
            self.speaking = isinstance(frame, BotStartedSpeakingFrame)
            self.thinking = False
        else:
            return

        self.show()

    def gate(self, awake):
        """The wake gate opened or closed."""
        if not awake:
            self.active_calls.clear()
            if self.cancel_ack:
                self.cancel_ack()

        self.awake = awake
        self.thinking = self.thinking and awake  # asleep, nothing is coming
        self.show()

    def show(self, level=0):
        if self.speaking:
            mode = "speaking"
        elif self.thinking or self.active_calls:
            mode = "thinking"
        else:
            mode = "listening" if self.awake else "standby"

        if mode != self.mode:
            self.mode = mode
            menu.state(mode)

        if self.display:
            self.display.update(mode, level)
