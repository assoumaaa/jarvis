"""Telnyx: the model, through Pipecat's OpenAI-compatible service."""

import os

from ..settings import secret

API = "https://api.telnyx.com/v2/ai"
# Fastest Telnyx-hosted model that handles Jarvis's tools: first token ~0.36 s vs ~0.48 s for GLM-5.3-Flash.
MODEL = "deepseek-ai/DeepSeek-V4.1-Flash-1214"


def key() -> str | None:
    """The API key, from the environment or the Keychain."""
    return os.getenv("TELNYX_API_KEY") or secret("jarvis-telnyx-api-key")
