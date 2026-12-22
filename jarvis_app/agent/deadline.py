"""Share a voice call's deadline with its synchronous worker via asyncio.to_thread."""

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

TIMEOUT = 25
_current = ContextVar("tool_deadline", default=None)


@dataclass
class Deadline:
    end: float


@contextmanager
def tool_budget():
    # Leave time for the result to reach Pipecat before its outer timeout.
    deadline = Deadline(time.monotonic() + TIMEOUT - 1)
    token = _current.set(deadline)
    try:
        yield
    finally:
        deadline.end = 0  # cancellation can't kill a running thread, but it can stop the next operation
        _current.reset(token)


def remaining(limit=TIMEOUT):
    """Check for cancellation before a side effect and cap any blocking wait."""
    deadline = _current.get()
    if deadline is None:
        return limit

    left = deadline.end - time.monotonic()
    if left <= 0:
        raise TimeoutError("Voice request expired")

    return min(limit, left)
