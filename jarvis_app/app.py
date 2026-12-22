"""Starts Jarvis: the log, the voice pipeline, his tools and the talk button. Runs until one of them stops."""

import asyncio
import os
import sys
import threading

from loguru import logger
from pipecat.workers.runner import WorkerRunner

from . import menu, tools
from .providers import telnyx
from .settings import STATE
from .voice import audio, services
from .voice.pipeline import Voice
from .web.display import Display


def start_log():
    """Keep normal logs to timings and events. Framework debug logs can contain private data."""
    debug = bool(os.getenv("JARVIS_DEBUG"))
    logger.remove()
    logger.add(
        STATE / "voice.log",
        diagnose=False,  # no variables in tracebacks
        level="DEBUG" if debug else "INFO",
        filter=lambda r: debug or (r["name"] or "").startswith("jarvis_app"),
        format="{time:YYYY-MM-DD HH:mm:ss} {message}",
        rotation="1 MB",
        retention=1,
    )


def pass_on_presses(voice, closed):
    for _ in menu.presses():
        voice.toggle()
    voice.loop.call_soon_threadsafe(closed.set)


async def listen():
    start_log()
    with logger.catch(message="Stopped by an error", reraise=True):
        await run()


async def run():
    if not audio.HELPER.exists():
        sys.exit("Run ./setup.sh first: it builds the audio helper.")
    await asyncio.to_thread(services.recogniser)
    display = Display() if os.getenv("JARVIS_DISPLAY") == "1" else None
    helper = await audio.helper()
    async with telnyx.client() as http:
        voice = Voice(http, helper, display)
        voice.use(tools.load(voice))
        closed = asyncio.Event()  # the menu bar app quit or crashed: without it nobody could stop him
        threading.Thread(target=pass_on_presses, args=[voice, closed], daemon=True).start()
        runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        await runner.add_workers(voice.worker)
        jobs = {"the pipeline": runner.run(), "the audio helper": helper.wait(), "the menu bar app": closed.wait()}
        if display:
            jobs["the display"] = display.run()
        jobs = [asyncio.create_task(job, name=name) for name, job in jobs.items()]
        logger.info("voice  ready")
        voice.status.show()
        try:  # until the helper stops (a new microphone, say): the menu app starts Jarvis again
            stopped, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            for job in stopped:
                logger.opt(exception=job.exception()).warning(f"voice  stopping: {job.get_name()} ended")
        finally:
            if helper.returncode is None:
                helper.kill()
            await runner.cancel()
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
