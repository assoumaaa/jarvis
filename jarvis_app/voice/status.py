"""What Jarvis is doing, for the menu bar and the status display: standby, listening, thinking or speaking."""

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    ErrorFrame,
    FunctionCallsStartedFrame,
    InterruptionFrame,
    LLMFullResponseStartFrame,
    LLMMarkerFrame,
    UserStartedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.turns.user_turn_completion import USER_TURN_COMPLETE_MARKER

from .. import menu

THINKING = (LLMFullResponseStartFrame, FunctionCallsStartedFrame)
# ...until he speaks, the user does, or the reply is held back (a ◐ or ○ marker) or fails.
DONE_THINKING = (UserStartedSpeakingFrame, InterruptionFrame, LLMMarkerFrame, ErrorFrame)


class Status(BaseObserver):
    def __init__(self, display=None, **kwargs):
        super().__init__(**kwargs)
        self.display = display
        self.awake = self.thinking = self.speaking = False
        self.mode = None

    async def on_push_frame(self, data: FramePushed):
        frame = data.frame
        if not data.first_push:
            return
        if isinstance(frame, THINKING):
            self.thinking = True
        elif isinstance(frame, DONE_THINKING) and getattr(frame, "marker", None) != USER_TURN_COMPLETE_MARKER:
            self.thinking = False
        elif isinstance(frame, (BotStartedSpeakingFrame, BotStoppedSpeakingFrame)):
            self.speaking = isinstance(frame, BotStartedSpeakingFrame)
            self.thinking = False
        else:
            return
        self.show()

    def gate(self, awake):
        """The wake gate opened or closed."""
        self.awake = awake
        self.thinking = self.thinking and awake  # asleep, nothing is coming
        self.show()

    def show(self, level=0):
        mode = (
            "speaking" if self.speaking else "thinking" if self.thinking else "listening" if self.awake else "standby"
        )
        if mode != self.mode:
            self.mode = mode
            menu.state(mode)
        if self.display:
            self.display.update(mode, level)
