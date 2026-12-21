"""Telnyx: the model (through Pipecat's OpenAI-compatible service) and Benedict's voice."""

import os

import httpx

from ..settings import SPEAKING_RATE, secret

API = "https://api.telnyx.com/v2"
# Fastest Telnyx-hosted model that handles Jarvis's tools: first token ~0.36 s vs ~0.48 s for GLM-5.3-Flash.
MODEL = "deepseek-ai/DeepSeek-V4.1-Flash-1214"
BENEDICT = "Telnyx.Ultra.7cf0e2b1-8daf-4fe4-89ad-f6039398f359"


def key():
    return os.getenv("TELNYX_API_KEY") or secret("jarvis-telnyx-api-key")


def client():
    token = key()
    return httpx.AsyncClient(
        base_url=API,
        timeout=httpx.Timeout(18, connect=5),
        limits=httpx.Limits(keepalive_expiry=300),  # skip TLS setup between turns
        headers={"Authorization": "Bearer " + token} if token else {},
    )


async def speech(http, text):
    """Benedict as 16-bit mono PCM, yielded as it's generated (first audio in ~0.35 s)."""
    body = {
        "voice": BENEDICT,
        "text": text,
        "output_type": "binary_output",
        "telnyx": {"response_format": "pcm", "sampling_rate": SPEAKING_RATE},
    }
    async with http.stream("POST", "/text-to-speech/speech", timeout=8, json=body) as response:
        if response.is_error:
            await response.aread()  # keep Telnyx's reason for the log
        response.raise_for_status()
        async for chunk in response.aiter_bytes():
            yield chunk
