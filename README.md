<h1 align="center"><img src="assets/jarvis.png" width="100%" alt="Jarvis"></h1>

<p align="center">
A hands-free voice assistant for macOS. Say <b>“Hey Jarvis”</b>, ask, and he answers out loud or gets it done.<br>
Wake word and speech recognition run on your Mac.<br>
Built on <a href="https://github.com/pipecat-ai/pipecat">Pipecat</a>, with <a href="https://telnyx.com">Telnyx</a> for the LLM and the voice.
</p>

---

## What you can say

| | |
| --- | --- |
| “Hey Jarvis, what's 15% of 240?” | Answers in a sentence |
| “Jarvis, open Spotify and put it on the left” | Opens apps, moves windows, runs Shortcuts |
| “How long to the airport from home?” | Checks Google Maps in your browser and reads it out |
| “Set a pasta timer for 8 minutes” | Chimes and tells you when it's done |
| “Turn the desk lamp purple” | Controls Govee lights |
| “Research standing desks under $400 and make me a page” | Hands the job to a coding agent and tells you when it's ready |
| “Use Opus for that one” · “Stop that thread” | Picks the agent's model, or interrupts its work |
| “That's all, Jarvis” | Goes back to sleep |

After he answers, he keeps listening for a few seconds, so a follow-up needs no wake word. Talk over him and he stops.

## How it works

```mermaid
flowchart LR
    mic([🎙️ Microphone]) --> gate{Wake gate<br/>heard his name?}
    gate -- no --> mic
    gate -- yes --> stt[Transcribe<br/>speech → text]
    stt --> turn{Finished<br/>talking?}
    turn -- not yet --> stt
    turn -- yes --> llm[LLM<br/>answers or uses a tool]
    llm --> tts[Text to speech]
    tts --> speaker([🔊 Speaker])
```

| Step | What it does | Runs on |
| --- | --- | --- |
| Wake gate | Nothing goes further until it hears “Hey Jarvis” ([openWakeWord](https://github.com/dscripka/openWakeWord)) or his name at the start or end of a sentence. If the name only came up in conversation, the LLM is told to stay out of it | Your Mac |
| Speech to text | [Cohere Transcribe 2](https://huggingface.co/CohereLabs/cohere-transcribe-2.0) turns what you said into text, also from across the room | Your Mac |
| Turn-taking | Pipecat decides when you've finished (voice activity, [Smart Turn](https://github.com/pipecat-ai/smart-turn), then the model itself) and stops him when you talk over him | Your Mac |
| LLM | DeepSeek V4.1 Flash answers, or calls one of the tools below | [Telnyx](https://telnyx.com) |
| Text to speech | Telnyx's “Benedict” voice, streamed sentence by sentence. [Kokoro](https://github.com/thewh1teagle/kokoro-onnx) speaks offline if Telnyx can't | Telnyx (Kokoro on your Mac) |

Your audio never leaves the Mac. Telnyx gets text: the conversation, what the tools found, your profile and the replies
to speak.

## Tools

| Tool | What it does | Needs |
| --- | --- | --- |
| `mac` | Opens apps and links, runs AppleScript and Shortcuts, moves windows | — |
| `timer` | Countdown timers, named or not. They survive a restart | — |
| `browser` | Reads and uses pages in your browser: directions, prices, anything on screen | The Ardia browser and its `ardia` CLI |
| `lamp` | Power, brightness, colour and white temperature | Govee lamps and an API key |
| `t3` | Hands bigger jobs to [T3 Code](https://github.com/pingdotgg/t3code) agents, tells you when they're done, stops them | T3 Code and its `t3` CLI |
| `standby` | Goes back to sleep when you say goodbye | — |
| `ignore` | Stays quiet when he was only mentioned, not called | — |

A tool whose needs aren't met is left out. `t3` starts agents on the model you name, else T3's default for the project,
else the model you used last.

### Add your own

A tool is a plain Python function in a file of the same name. Its type hints and docstring are all the model sees:

```python
# jarvis_app/tools/dice.py
import random
from typing import Annotated

from pydantic import Field


def dice(sides: Annotated[int, Field(ge=2, le=100)] = 6):
    """Roll a die with this many sides."""
    return f"Rolled a {random.randint(1, sides)}."
```

That's all: Jarvis has it the next time he starts. The model's arguments are checked against the type hints, and every
tool gets a `say` field for a few words spoken while it runs (“Rolling, sir.”). A tool can also say when it's available,
keep something running or speak up later: see [`tools/__init__.py`](jarvis_app/tools/__init__.py).

## Get started

You need:

- **A Mac** with Xcode Command Line Tools (`xcode-select --install`). Speech recognition needs Apple silicon and
  about 2.5 GB of memory.
- **A Telnyx API key**, for the LLM and the voice.
- **A microphone and speaker that cancel echo**: any USB conference speakerphone, or headphones. Otherwise Jarvis hears
  himself through the speaker.

```sh
git clone https://github.com/assoumaaa/jarvis.git && cd jarvis
./setup.sh                 # Python, ~3 GB of speech models, the audio helper
security add-generic-password -a jarvis -s jarvis-telnyx-api-key -w    # paste your Telnyx key when asked
./jarvis profile           # optional: your name, city, saved places like home, and names he should recognise
./jarvis                   # say “Hey Jarvis”, or press Enter to talk
```

Everything of yours stays out of this folder, in `~/Library/Application Support/JarvisMini`: your profile, lamps, timers
and the log. For lamps, add a Govee key the same way (`-s jarvis-govee-api-key`) and put a `lamps.json` there, like
[`config/lamps.example.json`](jarvis_app/config/lamps.example.json).

### Menu bar app

```sh
./macos/install.sh
```

This builds `~/Applications/Jarvis.app` and starts it at login. From the menu bar you can see what he's doing, talk,
pause the microphone and open a status display on any screen on your Wi-Fi. A speakerphone's call button is his talk
button.

## Make it yours

| To change | Edit |
| --- | --- |
| His personality and rules | [`config/instructions.md`](jarvis_app/config/instructions.md) |
| Names he mishears | `words` in your profile: the LLM uses them to work out what you meant |
| Wake-word sensitivity, how long he waits for you to finish | [`settings.py`](jarvis_app/settings.py) |
| The model or the voice | [`providers/telnyx.py`](jarvis_app/providers/telnyx.py), or swap in any [Pipecat service](https://docs.pipecat.ai) in [`voice/pipeline.py`](jarvis_app/voice/pipeline.py) |

## Project layout

```
jarvis_app/
  app.py       starts everything and logs why it stopped
  voice/       the Pipecat pipeline: audio, wake gate, speech to text and back, status
  agent/       what the model is told, and how its tool calls run
  tools/       one file per tool
  providers/   Telnyx and Govee
  config/      his instructions, and templates for your profile and lamps
  web/         the status display
macos/         the menu bar app, the call button and the audio helper (Swift)
tests/
```

The log is in `~/Library/Application Support/JarvisMini/voice.log`. Run the tests with `.venv/bin/python -m unittest`.
