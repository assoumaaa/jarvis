"""Saying goodbye."""

from ..agent.registry import Result


def standby() -> Result:
    """Stop listening after the reply when the user says goodbye, stop listening, Jarvis off or that's all."""
    return Result("ok", "Standby scheduled after reply.", standby="after_reply")
