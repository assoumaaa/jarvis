"""Staying out of talk that wasn't for him."""

from ..agent.registry import Result


def ignore() -> Result:
    """Go back to sleep silently when the user mentions Jarvis to someone else, is dictating or
    on a call, or it's a TV or video. Never for a request, a question or a greeting to you."""
    return Result("ok", "Not addressed to Jarvis.", standby="silent")
