<h1 align="center"><img src="assets/jarvis.png" width="100%" alt="Jarvis, an AI Alexa alternative for Mac"></h1>

<p align="center">
<b>An open-source AI replacement for Alexa that lives on your Mac.</b><br>
Say <b>“Hey Jarvis”</b>, ask, and he answers out loud or gets it done.<br>
Wake word, speech recognition and his voice run on your Mac.<br>
Built on <a href="https://github.com/pipecat-ai/pipecat">Pipecat</a>, with <a href="https://telnyx.com">Telnyx</a> for the LLM.
</p>

---

## Replacing Alexa

Jarvis is an alternative to Alexa, Siri or Google Home for anyone with a Mac that stays on, like a Mac mini, and a
speakerphone. An LLM works out what you mean, so there are no set phrases to learn.

| With Alexa | With Jarvis |
| --- | --- |
| Timers, alarms and reminders | Timers on the Mac, alarms and reminders on your iPhone |
| Music | Anything on Spotify, turned down while you talk |
| Smart home | Govee lights, a Samsung TV, a SwitchBot button, and anything a Mac Shortcut can run |
| Skills | [One Python file each](#add-your-own), which a coding agent can write for you |
| Routines and preferences | Tell him once and he remembers. No scheduled routines yet |
| Recordings in the cloud | Audio stays on your Mac. Only text goes to the LLM |

He needs an Apple silicon Mac and a Telnyx API key. He doesn't run on Windows, Linux, a Raspberry Pi or an Echo, and
he listens in one room.

## What you can say

| | |
| --- | --- |
| “Hey Jarvis, what's 15% of 240?” | Answers in a sentence |
| “Jarvis, open Spotify and put it on the left” | Opens apps, moves windows, runs Shortcuts |
| “How long to the airport from home?” | Checks Google Maps in your browser and reads it out |
| “Set a pasta timer for 8 minutes” | Chimes and tells you when it's done |
| “Wake me up at 7” · “Remind me to call the bank at 5” | Rings your iPhone like an alarm, and shows in its Reminders |
| “Play some Fairuz” · “Louder” · “Skip this one” | Controls Spotify, and turns it down while you talk |
| “Turn the desk lamp purple” | Controls Govee lights |
| “Mute the TV and turn the AC off” | Mutes the TV and presses the AC toggle once |
| “Research standing desks under $400 and make me a page” | Posts the result in T3 chat |
| “Check the second one instead” | Continues the same task in T3 |
| “Use Opus for that one” · “Stop that thread” | Picks the agent's model, or interrupts its work |
| “That's all, Jarvis” | Goes back to sleep |

After he answers, he keeps listening for a few seconds, so a follow-up needs no wake word. Talk over him and he stops.

### Background tasks

With T3 running, Jarvis gives one short confirmation and leaves the results in chat. Ask him to read the
result aloud if you want a spoken update. General tasks go directly to **No project**. Name a project to
work there, for example “Review the speech code in the Jarvis project.”

Follow-ups use the last thread, even after it finishes. For 30 minutes after a submission, Jarvis double-checks
whether a new request belongs with the previous task. Say “start a separate thread” to keep things apart.
Follow-ups inherit your spoken notification preference. If a submission is still pending, Jarvis declines
overlapping requests. If the outcome is uncertain, check T3 before submitting again.

For food and shopping, Jarvis asks the agent to compare options, flag unverified fees or delivery estimates,
and leave checkout to you. Review the links and any pending approvals in T3. The agent follows these instructions. Your
browser and account permissions stay unchanged.

## How it works

```mermaid
flowchart LR
    mic([🎙️ Microphone]) --> gate{Wake gate<br/>heard his name?}
    gate -- no --> mic
    gate -- yes --> stt[Transcribe<br/>speech → text]
    stt --> turn{Finished<br/>talking?}
    turn -- not yet --> stt
    turn -- yes --> llm[LLM<br/>answers or uses a tool]
    llm -- action --> tool[Tool]
    tool -- result --> llm
    llm -- final reply --> tts[Text to speech]
    tts --> speaker([🔊 Speaker])
```

| Step | What it does | Runs on |
| --- | --- | --- |
| Wake gate | Nothing goes further until it hears “Hey Jarvis” ([openWakeWord](https://github.com/dscripka/openWakeWord)) or his name at the start or end of a sentence. If the name only came up in conversation, the LLM is told to stay out of it | Your Mac |
| Speech to text | [Cohere Transcribe 2](https://huggingface.co/CohereLabs/cohere-transcribe-2.0) turns what you said into text, also from across the room | Your Mac |
| Turn-taking | Pipecat decides when you've finished (voice activity, [Smart Turn](https://github.com/pipecat-ai/smart-turn), then the model itself) and stops him when you talk over him | Your Mac |
| LLM | DeepSeek V4.1 Flash answers, or calls one of the tools below | [Telnyx](https://telnyx.com) |
| Text to speech | [NeuTTS Mini 1](https://github.com/neuphonic/neutts) speaks the final reply one sentence at a time | Your Mac |

Microphone audio stays on your Mac. Telnyx receives the transcript, conversation, profile, saved preferences,
and tool results including web text, and writes the replies. The default endpoint uses
[latency-based routing](https://developers.telnyx.com/docs/inference/data-residency) without a region guarantee.

## Tools

| Tool | What it does | Needs |
| --- | --- | --- |
| `mac` | Opens apps and links, runs AppleScript and Shortcuts, moves windows | — |
| `timer` | Countdowns, spoken here and kept across a restart. Alarms and reminders, on your iPhone | For the iPhone: [a shortcut](#alarms-on-your-iphone) |
| `spotify` | Plays any artist, song, album or playlist, on the Mac or an Echo, pause, skip, shuffle and volume | The Spotify app. To search: [a free key](#music) and Spotify Premium |
| `browser` | Reads and uses pages in your browser: directions, prices, anything on screen | The Ardia browser and its `ardia` CLI |
| `memory` | Keeps your preferences, and what worked, across restarts | — |
| `switchbot` | Presses the AC power button once | SwitchBot Bot in press mode, hub and API credentials |
| `tv` | Samsung TV power, volume and mute | Local Tizen TV, remote pairing for power off, network wake for power on |
| `lamp` | Power, brightness, colour and white temperature | Govee lamps and an API key |
| `t3` | Hands bigger jobs to [T3 Code](https://github.com/pingdotgg/t3code) agents and follows up in the same chat | T3 Code and its `t3` CLI |
| `standby` | Goes back to sleep when you say goodbye | — |
| `ignore` | Stays quiet when he was only mentioned, not called | — |

A tool whose needs aren't met is left out. `t3` starts agents on the model you name, else T3's default for the project,
else the most recent model in that project or across T3.

### Music

Say “Play some Fairuz” or “Play the album Thriller.” He finds it with Spotify's Web API and plays it in the Spotify app
on this Mac. For that, [create an app](https://developer.spotify.com/dashboard/create) with your Premium account, with
`http://127.0.0.1:8000/callback` as its redirect URI, and save its two keys:

```sh
security add-generic-password -a jarvis -s jarvis-spotify-id -w
security add-generic-password -a jarvis -s jarvis-spotify-secret -w
```

To say “Play Fairuz on the Alexa” or “Move the music to the Mac”, link Spotify in the Alexa app and let Jarvis control
your speakers, which Spotify asks for again every six months:

```sh
.venv/bin/python -m jarvis_app.providers.spotify
```

He can't see your private playlists. Name those yourself in `~/Library/Application Support/JarvisMini/spotify.json`, with
links from **Share → Copy link**. This works without a key too:

```json
{"Relax": "https://open.spotify.com/playlist/..."}
```

Then say “Play Relax.” The music dips while he's awake: `MUSIC_DIP` in [`settings.py`](jarvis_app/settings.py) sets how far.

### Teaching Jarvis

Say “Remember that I prefer walking directions.” Ask “What do you remember?” to review his notes, or “Forget my
preference for walking directions.” A correction to the same topic replaces the old note. When something takes a
correction or a second try, he can also note what worked, so that next time he goes straight there.
The notes are in `~/Library/Application Support/JarvisMini/preferences.json`, and every request carries them to the LLM.
Keep credentials and private codes out of them.

### Browser tabs

Web tasks use a separate Ardia session, through an `ardia mcp` process kept running. Tab discovery returns IDs
and hosts. If Ardia loses access to a tab, Jarvis can select it by ID in the background. Some sites detach and
remain unavailable.

### SwitchBot AC setup

Add the Bot's device ID and your SwitchBot token and secret to the Keychain, then restart Jarvis:

```sh
security add-generic-password -a jarvis -s jarvis-switchbot-bot -w
security add-generic-password -a jarvis -s jarvis-switchbot-token -w
security add-generic-password -a jarvis -s jarvis-switchbot-secret -w
```

“AC on” and “AC off” press the same button.
Jarvis cannot tell whether the AC is on: he presses the button once and takes it as done.

### Samsung TV setup

With the TV on and on the same network, run `.venv/bin/python -m jarvis_app.providers.samsung TV_IP --pair`
from the project directory, replacing `TV_IP` with its local address. Select Allow for Jarvis on the TV.
Restart Jarvis after first setup. The local pairing token stays in the Mac user's application support folder.
Say “Jarvis, pair my TV” to finish pairing or reconnect after access is revoked. Power on requires network wake
(“Power On with Mobile” on supported TVs). Power off sends a single remote key only after checking the TV is on.

Try “TV volume up by five”, “set TV volume to twenty”, “mute the TV”, or “turn the TV off”.

### Add your own

A tool is a plain Python function in a file of the same name. Its type hints and docstring are all the model sees:

```python
# jarvis_app/tools/dice.py
import random
from typing import Annotated

from pydantic import Field

from ..agent.registry import Result


def dice(sides: Annotated[int, Field(ge=2, le=100)] = 6) -> Result:
    """Roll a die with this many sides."""
    return Result("data", f"Rolled a {random.randint(1, sides)}.")
```

Jarvis loads the tool at startup and checks arguments against its type hints. Every tool returns a `Result`
with a status and a factual detail. Use `data` for repeatable queries and `ok` for actions, as soon
as they're sent. Other outcomes are `partial`, `needs_input`, `error` and `unknown`.
The runner skips duplicate actions within a request. Only the model's final answer goes to speech.
Make it an `async def` if it waits for anything, like a website or another command: a plain function that waits would
hold up the microphone. Talking over Jarvis stops it where it waits.
See [tool setup](jarvis_app/tools/__init__.py) for availability checks and background notifications.

## Get started

You need:

- **A Mac** with Xcode Command Line Tools (`xcode-select --install`). Speech recognition needs Apple silicon and
  about 2.5 GB of memory.
- **A Telnyx API key**, for the LLM.
- **A free Hugging Face account**, for his voice: accept the terms of
  [NeuTTS Mini 1](https://huggingface.co/neuphonic/neutts-mini-1), then run `.venv/bin/hf auth login` when `setup.sh` asks.
  Its [license](https://github.com/neuphonic/neutts/blob/main/LICENSE) limits large commercial use.
- **A microphone and speaker that cancel echo**: any USB conference speakerphone, or headphones. Otherwise Jarvis hears
  himself through the speaker.

```sh
git clone https://github.com/assoumaaa/jarvis.git && cd jarvis
./setup.sh                 # Python, ~3 GB of speech models, the audio helper
security add-generic-password -a jarvis -s jarvis-telnyx-api-key -w    # paste your Telnyx key when asked
./jarvis profile           # optional: your name, city, saved places like home, and names he should recognise
./jarvis                   # say “Hey Jarvis”, or press Enter to talk
```

### Keys and settings

Only the Telnyx key is required. Nothing of yours is stored in this folder, so there's no `.env` to fill in or leak.

| What | Where |
| --- | --- |
| Telnyx key | Keychain, as `jarvis-telnyx-api-key`, or `TELNYX_API_KEY` in the environment |
| Govee key | Keychain, as `jarvis-govee-api-key` |
| SwitchBot device ID and keys | Keychain: [the commands](#switchbot-ac-setup) |
| Your name, city and places | `./jarvis profile` |
| Lamps | `lamps.json`, like [`config/lamps.example.json`](jarvis_app/config/lamps.example.json) |
| Playlists | `spotify.json`: [an example](#music) |
| His voice, volume and wait times | [`settings.py`](jarvis_app/settings.py) |

The two `.json` files go in `~/Library/Application Support/JarvisMini`, where he also keeps timers, notes and the log.
To add a key: `security add-generic-password -a jarvis -s NAME -w`, then paste it when asked.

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
| His voice | `VOICE` and its loudness, `VOICE_GAIN`, in [`settings.py`](jarvis_app/settings.py), or [one of your own](#his-voice) |
| The model | [`providers/telnyx.py`](jarvis_app/providers/telnyx.py), or swap in any [Pipecat service](https://docs.pipecat.ai) in [`voice/pipeline.py`](jarvis_app/voice/pipeline.py) |

### Alarms on your iPhone

They go into Apple Reminders as urgent ones, which ring through silent mode on iOS 26.2 or newer. Sign in to iCloud on
the Mac with Reminders on. Then, in the Shortcuts app, make a shortcut named **Jarvis Alarm** with these actions:

1. Get Dictionary from **Shortcut Input**
2. Get Value for `title` in the Dictionary, then Get Value for `at` in the Dictionary
3. Get Dates from the second value
4. New Reminder: the first value, with **Alert** at the Dates, and **Urgent** ticked under its arrow
5. Text: `set`

Ask him for a reminder and choose **Always Allow** when macOS asks. To repeat one, open it on the phone.

### His voice

He can speak in any voice you have permission to copy, from 5 to 8 seconds of clean speech and the exact words said in it.
Make the voice once with `.venv/bin/python`, then restart him:

```python
from pathlib import Path
from neutts import NeuTTSMini

mine = Path.home() / "Library/Application Support/JarvisMini/voice"
words = "Every word said in the recording."
model = NeuTTSMini(".models/neutts-mini-1", telemetry=False)
model.add_voice("mine", "recording.wav", words, save_as=f"{mine}.mtv")
mine.with_suffix(".txt").write_text(words)
```

Delete `voice.mtv` to go back.

## Project layout

```
jarvis_app/
  app.py       starts everything and logs why it stopped
  voice/       the Pipecat pipeline: audio, wake gate, speech to text and back, status
  agent/       what the model is told, and how its tool calls run
  tools/       one file per tool
  providers/   Telnyx, Samsung and Govee
  config/      his instructions, and templates for your profile and lamps
  web/         the status display
macos/         the menu bar app, the call button and the audio helper (Swift)
tests/
```

The log is in `~/Library/Application Support/JarvisMini/voice.log`. Normal logs record timings and events,
including tool status codes but omitting spoken text, arguments and result details. Older logs and framework traces with `JARVIS_DEBUG=1`
can contain private data. Run the tests with `.venv/bin/python -m unittest`.

## License

[MIT](LICENSE). The models he downloads have their own terms.
