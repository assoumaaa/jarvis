"""What Jarvis is doing, for the menu bar and the status display: standby, listening, thinking or speaking."""

from typing import Any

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
    UserStartedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.turns.user_turn_completion import USER_TURN_COMPLETE_MARKER

from .. import menu
from ..web.display import Display

# An incomplete-turn marker, an interruption, or a failure ends the wait.
DONE_THINKING = (UserStartedSpeakingFrame, InterruptionFrame, LLMMarkerFrame, ErrorFrame)


class Status(BaseObserver):
    """Works out his mode from the frames that go by, and shows it when it changes."""

    def __init__(self, display: Display | None = None, **kwargs: Any) -> None:
        """Start out asleep, with nothing shown yet.

        Args:
            display: The status page, if there is one. The menu bar is always told.
            **kwargs: Passed on to Pipecat's observer.
        """
        super().__init__(**kwargs)
        self.display = display
        self.awake = self.thinking = self.speaking = False
        self.active_calls = set()
        self.mode = None

    async def on_push_frame(self, data: FramePushed) -> None:
        """Update from a frame, the first time it's passed on."""
        frame = data.frame
        if not data.first_push:
            return

        stopped = isinstance(frame, DONE_THINKING) and getattr(frame, "marker", None) != USER_TURN_COMPLETE_MARKER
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

    def gate(self, awake: bool) -> None:
        """The wake gate opened or closed."""
        if not awake:
            self.active_calls.clear()

        self.awake = awake
        self.thinking = self.thinking and awake  # asleep, nothing is coming
        self.show()

    def show(self, level: int = 0) -> None:
        """Send the mode to the menu bar if it changed, and to the display with how loud he is."""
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
