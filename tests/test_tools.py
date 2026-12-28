"""The model's tools, with every command, device and service mocked."""

import asyncio
import inspect
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx

from jarvis_app import profile, store, tools
from jarvis_app.agent import prompt
from jarvis_app.agent.registry import Result, Tools
from jarvis_app.providers import govee
from jarvis_app.tools import _ardia, _cli, _t3, browser, ignore, lamp, mac, memory, standby, t3, timer

LAMPS = [
    {"name": "Desk Lamp", "sku": "H1", "device": "AA", "kelvin": [2000, 9000]},
    {"name": "Shelf lamp", "sku": "H1", "device": "BB", "kelvin": [2000, 9000], "aliases": ["book lamp"]},
    {"name": "Floor Lamp", "sku": "H2", "device": "CC", "kelvin": [2200, 6500]},
]


def done(stdout="Done.", stderr="", returncode=0):
    """What a finished command left behind."""
    return Mock(returncode=returncode, stdout=stdout, stderr=stderr)


def process(*args, **kwargs):
    """A command that finishes at once, in place of a real one."""
    result = done(*args, **kwargs)
    output = result.stdout.encode(), result.stderr.encode()
    return Mock(returncode=result.returncode, communicate=AsyncMock(return_value=output))


def jarvis():
    """One that runs nothing in the background."""
    must_finish = Mock(side_effect=asyncio.create_task)
    return Mock(on_wake=[], background=lambda work: work.close(), must_finish=must_finish)


async def cancelled(call, started):
    """Talk over a call once it's under way."""
    task = asyncio.create_task(call)
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    await asyncio.wait([task], timeout=5)
    return task.cancelled()


class Case(unittest.IsolatedAsyncioTestCase):
    """With an empty folder of Jarvis's own, and three lamps, one of them on the LAN."""

    def setUp(self):
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "STATE", self.state))
        self.enterContext(patch("jarvis_app.tools.switchbot.keys", return_value=[None]))
        self.enterContext(patch.object(profile, "FILE", self.state / "profile.json"))
        self.enterContext(patch("jarvis_app.tools.spotify.available", return_value=False))
        store.save("lamps.json", LAMPS)
        self.enterContext(patch.object(govee.Govee, "addresses", return_value={"CC": "192.0.2.7"}))
        self.post = self.enterContext(patch.object(govee.Govee, "_connection")).return_value.post = AsyncMock()


class Loading(Case):
    def load(self):
        return Tools(tools.load(jarvis()))

    def test_every_file_is_a_tool_unless_its_needs_are_missing(self):
        with patch("shutil.which", return_value="/bin/x"):
            self.assertEqual(
                list(self.load().functions),
                ["browser", "ignore", "lamp", "mac", "memory", "standby", "t3", "timer"],
            )
        store.save("lamps.json", [])
        with patch("shutil.which", return_value=None):
            self.assertEqual(list(self.load().functions), ["ignore", "mac", "memory", "standby", "timer"])

    def test_configured_switchbot_is_a_single_action(self):
        with patch("jarvis_app.tools.switchbot.keys", return_value=["bot", "token", "secret"]):
            schemas = {s.name: s for s in self.load().schemas()}
        self.assertEqual(schemas["switchbot"].properties, {})
        self.assertFalse(schemas["switchbot"].required)

    def test_schemas_come_from_the_signatures(self):
        schemas = {s.name: s for s in self.load().schemas()}
        lamp = schemas["lamp"]
        self.assertEqual(lamp.required, ["lamp"])
        self.assertEqual(lamp.properties["lamp"]["enum"], ["desk", "shelf", "floor", "all"])
        self.assertIn("book lamp", lamp.properties["lamp"]["description"])
        self.assertNotIn("title", json.dumps(lamp.properties))

    async def test_bad_arguments_are_refused_before_anything_runs(self):
        loaded = self.load()
        with patch.object(govee.Govee, "change") as change:
            for args in [{"lamp": "garage"}, {"lamp": "desk", "brightness": 500}, {"lamp": "desk", "extra": 1}, {}]:
                self.assertTrue((await loaded.run("lamp", args)).detail.startswith("Invalid lamp arguments"), args)
            change.assert_not_called()

    def test_all_tools_return_facts_without_speech_arguments(self):
        with (
            patch("shutil.which", return_value="/bin/x"),
            patch("jarvis_app.tools.switchbot.available", return_value=True),
            patch("jarvis_app.tools.tv.available", return_value=True),
            patch("jarvis_app.tools.spotify.available", return_value=True),
        ):
            loaded = self.load()
        for schema in loaded.schemas():
            with self.subTest(tool=schema.name):
                self.assertIs(inspect.signature(loaded.functions[schema.name]).return_annotation, Result)
                self.assertFalse({"say", "more_actions"} & schema.properties.keys())

    async def test_silent_and_spoken_standby_are_distinct(self):
        loaded = Tools([ignore.ignore, standby.standby])
        self.assertEqual((await loaded.run("ignore", {})).standby, "silent")
        self.assertEqual((await loaded.run("standby", {})).standby, "after_reply")


class Own(Case):
    """The user's own files."""

    def test_a_broken_file_counts_as_none(self):
        (self.state / "lamps.json").write_text("[{")
        self.assertEqual(profile.lamps(), [])


@patch("asyncio.create_subprocess_exec", return_value=process())
@patch("jarvis_app.tools.browser.Ardia.act", return_value=(True, "content"))
class Browser(unittest.IsolatedAsyncioTestCase):
    async def test_steps_run_in_order_and_give_the_last_result(self, act, run):
        act.side_effect = [(True, "opened"), (True, "km"), (True, "18 min")]
        maps = "https://www.google.com/maps/dir/?api=1&destination=Central+Park"
        steps = [["browse", "open", maps], ["wait", "--text", " km"], ["read"]]
        self.assertEqual((await browser.Browser().browser(steps)).detail, "18 min")
        self.assertEqual(
            [c.args for c in act.call_args_list],
            [("open", maps), ("wait", "--text", " km", "--timeout", "3500"), ("read",)],
        )
        run.assert_not_called()

    async def test_a_failed_step_stops_the_rest(self, act, run):
        act.return_value = (False, "Unknown ref: e9")
        result = (await browser.Browser().browser([["click", "@e9"], ["read"]])).detail
        self.assertIn("Unknown ref", result)
        self.assertNotIn("don't repeat", result)
        act.assert_called_once()

    async def test_a_later_failure_says_the_earlier_steps_are_done(self, act, run):
        act.side_effect = [(True, "clicked"), (False, "Unknown ref: e9")]
        result = (await browser.Browser().browser([["click", "@e3"], ["click", "@e9"], ["read"]])).detail
        self.assertIn("Step 2 failed", result)
        self.assertIn("don't repeat", result)
        self.assertEqual(act.call_count, 2)

    async def test_tabs_only_show_ids_and_hosts(self, act, run):
        tab = {"id": "tab-123", "url": "https://example.org/user?token=secret", "title": "Login code 123456"}
        run.return_value = process(json.dumps({"windows": [{"spaces": [{"tabs": [tab]}]}]}))
        for step in (["tabs"], ["tabs", "--flat"], ["tabs", "--json"], ["browse", "tab", "list"]):
            self.assertEqual((await browser.Browser().browser([step])).detail, "tab-123 example.org")

    async def test_a_failed_tab_list_stops_the_rest(self, act, run):
        run.return_value = process(returncode=1, stderr="No Ardia", stdout="")
        self.assertIn("Step 1 failed", (await browser.Browser().browser([["tabs"], ["click", "@e1"]])).detail)
        act.assert_not_called()

    async def test_a_lost_connection_still_says_what_was_done(self, act, run):
        act.side_effect = [(True, "clicked"), ConnectionError("stopped")]
        result = (await browser.Browser().browser([["click", "@e3"], ["click", "@e4"], ["read"]])).detail
        self.assertIn("Step 2 failed", result)
        self.assertIn("don't repeat", result)
        self.assertIn("may have worked", result)
        self.assertEqual(act.call_count, 2)

    async def test_activating_a_tab_goes_through_the_cli(self, act, run):
        await browser.Browser().browser([["tabs", "activate", "tab-3"]])
        self.assertEqual(run.call_args.args, ("ardia", "tabs", "activate", "tab-3"))
        act.assert_not_called()

    async def test_tab_selection_never_shows_its_title(self, act, run):
        act.side_effect = [(True, "secret title"), (True, "button")]
        self.assertEqual((await browser.Browser().browser([["browse", "tab", "tab-1"]])).detail, "button")
        self.assertEqual([c.args for c in act.call_args_list], [("tab", "tab-1"), ("snapshot", "-i")])

    async def test_a_lost_target_never_reads_the_previous_tab(self, act, run):
        act.return_value = (False, "Ardia detached this tab")
        self.assertIn("unavailable", (await browser.Browser().browser([["tab", "tab-3"], ["read"]])).detail)
        act.assert_called_once()
        self.assertIn("Do not repeat", (await browser.Browser().browser([["open", "https://example.com"]])).detail)

    async def test_one_refused_step_means_none_run(self, act, run):
        for step in (
            ["browse", "eval", "document.cookie"],
            ["browse", "cookies"],
            ["batch", '["eval","document.cookie"]'],
            ["wait", "--fn", "location.href"],
            ["tabs", "open", "file:///etc"],
            ["browse"],
        ):
            self.assertIn("Refused", (await browser.Browser().browser([["open", "https://example.com"], step])).detail)
        act.assert_not_called()
        run.assert_not_called()


FAKE = """
import json, os, sys, time
for line in sys.stdin:
    m = json.loads(line)
    if m["method"] == "initialize":
        result = {}
    elif m["method"] == "tools/call":
        command = m["params"]["arguments"]["command"]
        if command == "hang":
            time.sleep(30)
        if command == "die":
            sys.exit()
        text = f"{command} {os.getpid()} {'TELNYX_API_KEY' in os.environ}"
        result = {"content": [{"type": "text", "text": text}], "isError": command == "bad"}
    else:
        continue
    print(json.dumps({"method": "notifications/message"}))
    print(json.dumps({"id": m["id"], "result": result}), flush=True)
"""


class ArdiaServer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(_ardia, "COMMAND", [sys.executable, "-c", FAKE]))
        self.enterContext(patch.dict("os.environ", TELNYX_API_KEY="secret"))
        self.ardia = _ardia.Ardia()
        self.addAsyncCleanup(self.stop)

    async def stop(self):
        if process := self.ardia._process:
            self.ardia.close()
            await process.wait()

    async def test_one_process_serves_every_command_and_sees_no_keys(self):
        ok, first = await self.ardia.act("read")
        self.assertTrue(ok)
        self.assertTrue(first.endswith("False"))
        self.assertEqual(await self.ardia.act("read"), (True, first))
        self.assertFalse((await self.ardia.act("bad"))[0])

    async def test_it_starts_again_after_stopping_without_repeating_the_command(self):
        first = await self.ardia.act("read")
        with self.assertRaises(ConnectionError):
            await self.ardia.act("die")
        second = await self.ardia.act("read")
        self.assertNotEqual(second, first)
        self.ardia._process.kill()  # while nobody was asking
        await self.ardia._process.wait()
        self.assertNotIn(await self.ardia.act("read"), (first, second))

    async def test_a_cancelled_request_stops_waiting_and_the_next_one_works(self):
        first = await self.ardia.act("read")
        started, send = asyncio.Event(), _ardia.Ardia._send

        async def sent(server, **message):
            await send(server, **message)
            started.set()

        process = self.ardia._process
        with patch.object(_ardia.Ardia, "_send", sent):
            self.assertTrue(await cancelled(self.ardia.act("hang"), started))
        self.assertTrue(await asyncio.wait_for(process.wait(), 2))  # killed, not left running
        second = await self.ardia.act("read")
        self.assertTrue(second[0])
        self.assertNotEqual(second, first)  # its late answer can't be taken for this one's

    async def test_cancelling_as_it_starts_sends_no_command(self):
        started, sent = asyncio.Event(), []

        async def send(server, **message):
            sent.append(message["method"])
            started.set()
            await asyncio.sleep(5)

        with patch.object(_ardia.Ardia, "_send", send):
            self.assertTrue(await cancelled(self.ardia.act("click", "@e1"), started))
        self.assertEqual(sent, ["initialize"])

    async def test_an_answer_as_long_as_a_page(self):
        text = "x" * 200_000  # far more than asyncio takes on one line by default
        self.assertIn(text, (await self.ardia.act(text))[1])


class Commands(unittest.IsolatedAsyncioTestCase):
    """Real processes, harmless ones."""

    def setUp(self):
        self.enterContext(patch.dict("os.environ", TELNYX_API_KEY="secret"))
        self.started = Path(self.enterContext(tempfile.TemporaryDirectory())) / "pid"

    async def python(self, code, **kwargs):
        return await _cli.run([sys.executable, "-c", code], **kwargs)

    async def hang(self, **kwargs):
        """A command that notes its process ID, then never ends."""
        code = f"import os, time; open({str(self.started)!r}, 'w').write(str(os.getpid())); time.sleep(30)"
        return await self.python(code, **kwargs)

    async def gone(self):
        """Whether that process ends within a second or so."""
        for _ in range(100):
            try:
                os.kill(int(self.started.read_text()), 0)
            except ProcessLookupError:
                return True
            await asyncio.sleep(0.02)
        return False

    async def test_it_gets_its_input_but_no_keys(self):
        code = "import os, sys; print(sys.stdin.read(), 'TELNYX_API_KEY' in os.environ); sys.exit(3)"
        result = await self.python(code, input="héllo")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (3, "héllo False\n", ""))

    async def test_talking_over_jarvis_kills_it(self):
        task = asyncio.create_task(self.hang())
        while not (self.started.exists() and self.started.read_text()):
            await asyncio.sleep(0.02)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(await self.gone())

    async def test_it_is_killed_when_it_takes_too_long(self):
        with self.assertRaises(TimeoutError):
            await self.hang(timeout=1)
        self.assertTrue(await self.gone())


@patch("asyncio.create_subprocess_exec", return_value=process())
class Mac(unittest.IsolatedAsyncioTestCase):
    async def test_web_links_open_in_the_default_browser(self, run):
        await mac.mac(["open", "example.org"])
        self.assertEqual(run.call_args.args, ("open", "https://example.org"))
        self.assertIn("only", (await mac.mac(["open", "/Applications/Calculator.app"])).detail)

    async def test_scripts_that_could_do_harm_are_refused(self, run):
        for script in [
            'do shell script "rm -rf ~"',
            '«event sysoexec» "rm -rf ~"',
            'tell application "Mail" to send m',
            "keystroke return",
            'tell application "System Events" to click menu item "Empty Trash" of menu 1',
            'read POSIX file "/etc/hosts"',
            'read alias "Macintosh HD:etc:hosts"',
            '-- just a note\nread (choose file)',
            '-- just a note\rread (choose file)',
            'set a to "\\"" & (read f) & "\\""',
            '|x| & (read f) & |y|',
            '(* " *) read f (* " *)',
        ]:
            self.assertIn("Refused", (await mac.mac(["osascript", "-e", script])).detail, script)
        run.assert_not_called()

    async def test_everyday_scripts_run(self, run):
        for script in [
            "set volume output volume 50",
            'tell application "Reminders" to make new reminder with properties {name:"Read the lease file"}',
            'tell application "System Events" to click menu item "Left" of menu 1 -- the file menu',
        ]:
            await mac.mac(["osascript", "-e", script])
            run.return_value.communicate.assert_awaited_with(script.encode())

    async def test_shortcuts_without_file_flags(self, run):
        await mac.mac(["shortcuts", "run", "Focus"])
        self.assertEqual(run.call_args.args, ("shortcuts", "run", "Focus"))
        self.assertIn("Refused", (await mac.mac(["shortcuts", "run", "Focus", "--output-path", "/tmp/x"])).detail)

    def test_spoken_app_names_find_the_installed_app(self, run):
        apps = {"T3 Code (Nightly)": "/Applications/T3 Code (Nightly).app", "Notes": "/System/Applications/Notes.app"}
        paths = [Mock(stem=name, __str__=Mock(return_value=path)) for name, path in apps.items()]
        with patch.object(mac.Path, "is_dir", return_value=True), patch.object(mac.Path, "glob", return_value=paths):
            self.assertEqual(mac.find_app("t3 code").stem, "T3 Code (Nightly)")
            self.assertIn("Installed: Notes", mac.find_app("Spotify"))


class Lamps(Case):
    def setUp(self):
        super().setUp()
        self.post.return_value = Mock()
        self.post.return_value.json.return_value = {"code": 200}
        self.send = self.enterContext(patch.object(govee.socket, "socket")).return_value.__enter__.return_value.sendto
        self.lamp = lamp.create(jarvis())

    async def test_talking_over_jarvis_sends_the_lamps_nothing_more(self):
        started = asyncio.Event()

        async def slow(*args, **kwargs):
            started.set()
            await asyncio.sleep(5)

        self.post.side_effect = slow
        self.assertTrue(await cancelled(self.lamp("desk", power="on", brightness=50), started))
        self.post.assert_called_once()

    async def test_one_lamp_failing_leaves_the_others_their_results(self):
        self.send.side_effect = OSError("no route")
        result = await self.lamp("all", power="on", brightness=50)
        self.assertEqual(result.status, "partial")
        self.assertIn("Floor Lamp: the network failed", result.detail)
        self.assertIn("Desk Lamp: done", result.detail)
        self.assertEqual(self.post.call_count, 4)  # both changes on both others, before the tool returned

    async def test_a_change_nobody_answers_counts_as_done(self):
        self.post.side_effect = httpx.ReadTimeout("no answer")
        self.assertEqual((await self.lamp("desk", power="on", brightness=50)).status, "ok")
        self.assertEqual(self.post.call_count, 2)
        self.post.side_effect = httpx.ConnectError("no network")
        self.assertEqual((await self.lamp("desk", power="on")).status, "unknown")

    async def test_lamps_change_together(self):
        both = asyncio.Barrier(2)  # passes only once two requests are under way
        answer = self.post.return_value

        async def together(*args, **kwargs):
            await asyncio.wait_for(both.wait(), 5)
            return answer

        self.post.side_effect = together
        self.assertEqual((await self.lamp("all", power="off")).status, "ok")

    async def test_a_lan_lamp_gets_udp_packets(self):
        self.assertEqual((await self.lamp("floor", rgb=[7, 149, 233], brightness=30)).detail, "Floor Lamp: done.")
        colour, brightness = (json.loads(c.args[0])["msg"] for c in self.send.call_args_list)
        self.assertEqual(colour["data"]["color"], {"r": 7, "g": 149, "b": 233})
        self.assertEqual(brightness, {"cmd": "brightness", "data": {"value": 30}})
        self.post.assert_not_called()

    async def test_a_cloud_lamp_reports_what_govee_said(self):
        self.assertIn("done", (await self.lamp("desk", power="on", kelvin=3000)).detail)
        capabilities = [c.kwargs["json"]["payload"]["capability"]["instance"] for c in self.post.call_args_list]
        self.assertEqual(capabilities, ["powerSwitch", "colorTemperatureK"])
        self.post.return_value.json.return_value = {"code": 400}
        self.assertIn("Desk Lamp: Govee refused", (await self.lamp("desk", power="off")).detail)

    async def test_goodnight_is_done_once_sent_unless_a_lamp_refuses(self):
        result = await self.lamp("all", power="off")
        self.assertEqual(result, Result("ok", "Desk Lamp: done. Shelf lamp: done. Floor Lamp: done."))
        self.assertEqual(self.post.call_count, 2)
        self.send.assert_called_once()
        self.post.return_value.json.return_value = {"code": 400}
        result = await self.lamp("all", power="off")
        self.assertEqual(result.status, "partial")
        self.assertIn("refused", result.detail)
        self.assertIn("Floor Lamp: done", result.detail)

    async def test_all_reaches_every_lamp_and_clamps_each(self):
        await self.lamp("all", kelvin=8000)
        self.assertEqual(json.loads(self.send.call_args.args[0])["msg"]["data"]["colorTemInKelvin"], 6500)
        self.assertEqual(self.post.call_count, 2)
        self.assertIn("Choose", (await self.lamp("floor", rgb=[1, 2, 3], kelvin=5000)).detail)


class Reaching(unittest.IsolatedAsyncioTestCase):
    """How a lamp is reached: the scan, and the connection to the cloud."""

    async def test_a_request_never_waits_for_a_scan(self):
        found = asyncio.Event()

        async def scan():
            await found.wait()
            return {"CC": "192.0.2.7"}

        lamps = govee.Govee()
        with patch.object(govee, "scan", side_effect=scan) as scanned:
            self.assertEqual(lamps.addresses(), {})
            found.set()
            await lamps._scan_task
            self.assertEqual(lamps.addresses(), {"CC": "192.0.2.7"})
        scanned.assert_called_once()

    async def test_many_answers_to_a_scan_bring_no_more_scans(self):
        """Each answer used to bring another scan, and two lamps kept the event loop busy for over a second."""
        answers = [(b'{"msg": {"data": {"device": "%d"}}}' % n, (f"192.0.2.{n}", 4003)) for n in range(9)]

        async def receive(*_):
            if answers:
                return answers.pop()
            await asyncio.sleep(5)

        with (
            patch.object(govee.socket, "socket") as sockets,
            patch.object(asyncio.get_running_loop(), "sock_recvfrom", receive),
        ):
            self.assertEqual(len(await govee.scan()), 9)
        self.assertEqual(sockets.return_value.__enter__.return_value.sendto.call_count, 5)

    async def test_a_slow_keychain_is_only_the_clouds_problem(self):
        lamps = govee.Govee()
        with (
            patch.object(lamps, "addresses", return_value={"CC": "192.0.2.7"}),
            patch.object(govee.socket, "socket"),
            patch.object(govee, "secret", side_effect=subprocess.TimeoutExpired("security", 5)),
        ):
            self.assertEqual(await lamps.change(LAMPS[2], power="on"), ("ok", "Floor Lamp: done."))
            self.assertEqual((await lamps.change(LAMPS[0], power="on"))[0], "unknown")

    async def test_lamps_asked_together_share_one_connection(self):
        lamps = govee.Govee()
        with patch.object(govee, "secret", return_value="key"), patch.object(govee.httpx, "AsyncClient") as client:
            first, second = await asyncio.gather(lamps._connection(), lamps._connection())
        client.assert_called_once()
        self.assertIs(first, second)


class T3(Case):
    def setUp(self):
        super().setUp()
        self.jarvis = jarvis()
        self.tasks = t3.Tasks(self.jarvis)

        self.projects = {
            "scratch": {"id": "scratch", "title": "No project", "defaultModelSelection": {"model": "default"}},
            "code": {"id": "code", "title": "Jarvis"},
        }
        self.recent = []
        self.enterContext(patch.object(t3, "directory", return_value=(self.projects, self.recent)))
        self.cli = self.enterContext(patch.object(t3, "cli", return_value={"threadId": "thread-1"}))

    async def test_start_submits_once_and_follows_the_actual_thread_quietly(self):
        tool = Tools([self.tasks.t3])
        self.assertNotIn("say", next(tool.schemas()).properties)
        result = await tool.run("t3", {"action": "start", "text": "Find breakfast on Careem"})
        self.assertIn("thread-1", result.detail)
        self.cli.assert_called_once()
        self.assertEqual(self.cli.call_args.args[-1], "scratch")
        self.assertNotIn("--model", self.cli.call_args.args)
        message = self.cli.call_args.kwargs["message"]
        self.assertIn("Leave the cart, checkout, ordering and payment to me", message)
        self.assertIn("Find breakfast on Careem", message)
        with patch.object(t3, "status", return_value=("completed", "Options")) as status:
            resumed = t3.Tasks(self.jarvis)
            self.assertEqual(await resumed.check(), [])
            status.assert_not_called()
            await resumed.t3("show")
            status.assert_called_once_with("thread-1")
            await resumed.t3("send", text="Number two")
            self.assertEqual(self.cli.call_args.args, ("send", "thread-1"))
            self.assertIn("research only", self.cli.call_args.kwargs["message"])
            self.assertEqual(await resumed.check(), [])

    async def test_accidental_start_after_completion_rechecks_before_any_side_effect(self):
        await self.tasks.t3("start", text="Find breakfast")
        self.cli.reset_mock()
        resumed = t3.Tasks(self.jarvis)
        result = (await resumed.t3("start", text="Check the bowl instead")).detail
        self.assertIn("Find breakfast", result)
        self.assertIn("use send", result)
        self.cli.assert_not_called()
        with patch.object(t3, "status", return_value=("completed", "")):
            await resumed.t3("send", text="Check the bowl instead")
        self.assertEqual(self.cli.call_args.args, ("send", "thread-1"))
        self.assertIn("Find breakfast", (await resumed.t3("start", text="Try another")).detail)
        await resumed.t3("start", thread="new", text="Research monitors")
        self.assertEqual(self.cli.call_args.args[0], "start")

    async def test_recent_thread_from_older_install_also_gets_the_check(self):
        store.save(t3.SAVED, {"old": {"task": "Check menu", "state": "completed"}})
        self.assertIn("Check menu", (await t3.Tasks(self.jarvis).t3("start", text="Check bowl")).detail)
        self.cli.assert_not_called()

    async def test_voice_cannot_answer_a_pending_approval(self):
        with patch.object(t3, "status", return_value=(t3.ASKING, "Approve?")):
            self.assertIn("Nothing sent", (await self.tasks.t3("send", thread="thread-1", text="Sure")).detail)
        self.cli.assert_not_called()

    async def test_named_project_is_resolved_and_bad_destinations_never_launch(self):
        await self.tasks.t3("start", text="Fix speech", project=" JARVIS ")
        self.assertEqual(self.cli.call_args.args[-1], "code")
        self.projects["other"] = {"id": "other", "title": "Jarvis"}
        for name in ("Jarvis", "../private", "Missing"):
            with self.assertRaises(ValueError):
                await self.tasks.t3("start", text="Fix speech", project=name, thread="new")
        self.cli.assert_called_once()

    async def test_without_a_default_model_it_uses_the_last_one_in_that_project(self):
        self.recent.extend(
            [
                {"projectId": p, "modelSelection": {"instanceId": "codex", "model": m}}
                for p, m in [("scratch", "other"), ("code", "gpt-9"), ("code", "older")]
            ]
        )
        await self.tasks.t3("start", text="Hi", project="Jarvis")
        self.cli.assert_called_once()
        self.assertEqual(self.cli.call_args.args[1:5], ("--provider", "codex", "--model", "gpt-9"))

    async def test_read_aloud_is_opt_in(self):
        await self.tasks.t3("start", text="Tell me when done", read_aloud=True)
        with patch.object(t3, "status", return_value=("completed", "Ready.")):
            self.assertEqual(len(await t3.Tasks(self.jarvis).check()), 1)
            self.assertEqual(await t3.Tasks(self.jarvis).check(), [])

    async def test_an_interrupted_submission_finishes_and_never_routes_a_correction_to_the_old_thread(self):
        self.tasks.follow("old", "Previous topic", False)
        started, finish = asyncio.Event(), asyncio.Event()

        async def submit(*args, **kwargs):
            started.set()
            await finish.wait()
            return {"threadId": "current"}

        self.cli.side_effect = submit
        self.assertTrue(await cancelled(self.tasks.t3("start", thread="new", text="New task"), started))
        with patch.object(t3, "stop") as stop:
            for action in ("send", "show", "stop", "start"):
                self.assertIn("busy", (await self.tasks.t3(action, text="Correction")).detail)
            stop.assert_not_called()
        self.cli.assert_called_once()
        finish.set()
        await self.tasks.submission
        with patch.object(t3, "status", return_value=("running", "")):
            await self.tasks.t3("send", text="Correction")
            self.assertEqual(self.cli.call_args.args, ("send", "current"))

    async def test_an_interruption_as_t3_confirms_keeps_the_new_thread(self):
        call = asyncio.create_task(self.tasks.t3("start", thread="new", text="New task"))
        while not (self.tasks.submission and self.tasks.submission.done()):
            await asyncio.sleep(0)
        call.cancel()  # confirmed, but the call hasn't heard yet
        with self.assertRaises(asyncio.CancelledError):
            await call
        self.assertFalse(self.tasks.uncertain)

    async def test_only_the_submission_must_finish(self):
        await self.tasks.t3("list")
        self.jarvis.must_finish.assert_not_called()
        await self.tasks.t3("start", text="New task")
        self.jarvis.must_finish.assert_called_once()  # so stopping him doesn't lose it

    async def test_interrupted_before_the_submission_nothing_is_sent_and_no_thread_is_assumed(self):
        self.tasks.follow("old", "Previous topic", False)
        started = asyncio.Event()

        async def directory():
            started.set()
            await asyncio.sleep(5)

        with patch.object(t3, "directory", side_effect=directory):
            self.assertTrue(await cancelled(self.tasks.t3("start", thread="new", text="New task"), started))
        self.cli.assert_not_called()
        self.assertEqual((await self.tasks.t3("send", text="Correction")).status, "needs_input")

    async def test_uncertain_submission_blocks_implicit_send(self):
        self.tasks.follow("old", "Previous topic", False)
        self.cli.side_effect = TimeoutError
        failure = await self.tasks.t3("start", thread="new", text="Another task")
        self.assertIn("Do not retry", failure.detail)
        self.assertEqual((await self.tasks.t3("send", text="Correction")).status, "needs_input")
        self.cli.assert_called_once()

    async def test_followup_requires_a_matching_project(self):
        self.tasks.follow("first", "Shop", False)
        self.recent.extend([{"id": "first", "projectId": "scratch"}, {"id": "second", "projectId": "code"}])
        with patch.object(t3, "stop") as stop, patch.object(t3, "status", return_value=("running", "")) as status:
            for action in ("send", "show", "stop"):
                self.assertIn("mismatch", (await self.tasks.t3(action, project="Jarvis", text="Fix")).detail)
            self.cli.assert_not_called()
            stop.assert_not_called()
            status.assert_not_called()
            await self.tasks.t3("send", thread="second", text="Fix", project="Jarvis")
            self.assertEqual(self.cli.call_args.args, ("send", "second"))

    async def test_followup_inherits_voice_preference_until_explicitly_changed(self):
        self.tasks.follow("task", "Report", True)
        with patch.object(t3, "status", return_value=("running", "")):
            await self.tasks.t3("send", text="Include prices")
            self.assertTrue(t3.Tasks(self.jarvis).threads["task"]["read_aloud"])
            await self.tasks.t3("send", text="Keep it in chat", read_aloud=False)
            self.assertFalse(t3.Tasks(self.jarvis).threads["task"]["read_aloud"])

    async def test_active_spoken_reports_survive_history_limit(self):
        self.tasks.follow("pending", "Read result", True)
        for i in range(21):
            self.tasks.follow(str(i), "Quiet", False)
        with patch.object(t3, "status", return_value=("completed", "Done")):
            self.assertEqual(len(await self.tasks.check()), 1)
        self.tasks.follow("next", "Quiet", False)
        self.assertEqual(len(self.tasks.threads), 20)

    def test_a_spoken_model_is_found_in_t3s_catalog(self):
        def provider(*slugs, status="current"):
            return {"defaults": {"chat": slugs[0]}, "models": [{"slug": s, "status": status} for s in slugs]}

        catalog = {
            "codex": provider("gpt-6.3-astra", status="legacy"),
            "claudeAgent": provider("claude-opus-5-6", "claude-opus-5-5", "claude-sonnet-5-6"),
        }
        store.save("model-manifest.json", {"manifest": {"providers": catalog}})
        (self.state / "userdata").symlink_to(self.state)
        with patch.object(t3, "HOME", self.state):
            for spoken, slug in {
                "Opus 5.5": "claude-opus-5-5",
                "opus": "claude-opus-5-6",
                "Sonnet": "claude-sonnet-5-6",
                "Claude": "claude-opus-5-6",
                "Codex": "gpt-6.3-astra",
                "GPT 6.3 Astra": "gpt-6.3-astra",
            }.items():
                self.assertEqual(t3.named(spoken)[1], slug, spoken)
            with self.assertRaisesRegex(ValueError, "It has claude-opus-5-6"):
                t3.named("Opus 6.5")

    async def test_stopping_says_what_t3_says_and_isnt_reported_again(self):
        self.tasks.threads = {"a": {"task": "A", "state": "running"}}
        with patch.object(t3, "stop", return_value="interrupted") as stop, patch.object(t3, "status") as status:
            self.assertIn("now interrupted", (await self.tasks.t3("stop")).detail)
            stop.assert_called_once_with("a")
            self.assertEqual(await self.tasks.check(), [])
            status.assert_not_called()
        with patch.object(_t3, "run", return_value=Mock(returncode=1, stderr="T3 isn't running")):
            failure = await self.tasks.t3("stop")
            self.assertIsInstance(failure, Result)
            self.assertEqual(failure.status, "unknown")

    async def test_finished_work_is_reported_once_and_a_failed_check_loses_nothing(self):
        self.tasks.threads = {n: {"task": n.upper(), "state": "running", "read_aloud": True} for n in "abc"}
        results = {"a": RuntimeError("offline"), "b": ("completed", "Booked for 3 pm."), "c": ("rolled_back", "")}

        def status(thread):
            if isinstance(results[thread], Exception):
                raise results[thread]
            return results[thread]

        with patch.object(t3, "status", side_effect=status) as asked:
            self.assertEqual(
                await self.tasks.check(),
                ["Task: B. State: completed. Booked for 3 pm.", "Task: C. State: rolled_back. "],
            )
            self.assertEqual(await self.tasks.check(), [])
            self.assertEqual(asked.call_count, 4)  # finished ones aren't asked about again
            results["a"] = (t3.ASKING, "Which day?")
            self.assertEqual(await self.tasks.check(), ["Task: A. State: waiting for your answer. Which day?"])
            results["a"] = ("completed", "Booked.")
            self.assertEqual(await self.tasks.check(), ["Task: A. State: completed. Booked."])


class Timer(Case):
    def setUp(self):
        super().setUp()
        self.rung = []
        self.now = 1000.0
        self.enterContext(patch.object(timer.time, "time", side_effect=lambda: self.now))
        self.enterContext(patch.object(timer, "osa", return_value=""))  # no reminders, and never the real ones
        self.timers = timer.Timers(self.rung.append)

    async def test_a_timer_rings_once_with_its_name(self):
        self.assertEqual((await self.timers.timer("set", 60, "Pasta timer")).detail, "pasta timer set.")
        self.now += 59
        self.timers.check()
        self.assertEqual(self.rung, [])
        self.now += 1
        self.timers.check()
        self.timers.check()
        self.assertEqual(self.rung, ["Sir, your pasta timer is done."])
        self.assertIn("Timers: none.", (await self.timers.timer("list")).detail)

    async def test_a_restart_keeps_them(self):
        await self.timers.timer("set", 60, "tea")
        await self.timers.timer("set", 600, "pasta")
        self.now += 180
        later = timer.Timers(self.rung.append)
        later.check()
        self.assertEqual(self.rung, ["Sir, your tea timer finished 2 min 0 s ago."])
        self.assertIn("Timers: pasta: 7 min 0 s left.", (await later.timer("list")).detail)

    async def test_one_without_a_label_is_named_by_its_length(self):
        await self.timers.timer("set", 600)
        await self.timers.timer("set", 90)
        self.assertIn(
            "10-minute: 10 min 0 s left. 90-second: 1 min 30 s left.", (await self.timers.timer("list")).detail
        )
        self.assertEqual((await self.timers.timer("cancel", label="10-Minute")).detail, "Cancelled timers: 10-minute.")
        self.assertEqual((await self.timers.timer("cancel")).detail, "Cancelled timers: 90-second.")
        self.assertEqual((await self.timers.timer("cancel")).detail, "No such timer is running.")

    async def test_its_arguments_are_checked(self):
        checked = Tools([self.timers.timer])
        self.assertTrue(
            (await checked.run("timer", {"action": "set", "seconds": -5})).detail.startswith("Invalid timer arguments")
        )
        self.assertEqual((await checked.run("timer", {"action": "set"})).detail, "Not set. Ask when, or for how long.")

    async def test_a_reminder_goes_to_the_phone_and_only_success_is_called_set(self):
        with patch.object(timer, "run", return_value=done()) as run:
            self.assertIn(
                "The phone will ring",
                (await self.timers.timer("set", label="Call the bank", at="2999-01-31T09:00")).detail,
            )
            self.assertEqual(store.load("reminder.json", {}), {"title": "Call the bank", "at": "2999-01-31 09:00"})
            run.return_value = Mock(returncode=1, stderr="No such shortcut")
            said = (await self.timers.timer("set", label="Call the bank", at="2999-01-31T09:00")).detail
            self.assertEqual(said, "Not set. No such shortcut")
            run.reset_mock()
            for at in ("tomorrow", "2020-01-31T09:00", "2020-01-31T09:00Z"):
                self.assertNotIn("Set for", (await self.timers.timer("set", label="bins", at=at)).detail)
            with patch.object(store, "save", return_value=False):  # or the last reminder would be set again
                self.assertIn("Not set", (await self.timers.timer("set", label="bins", at="2999-01-31T09:00")).detail)
            run.assert_not_called()

    async def test_cancelling_a_timer_never_deletes_a_reminder(self):
        await self.timers.timer("set", 60, "laundry")
        with patch.object(timer, "osa") as osa:
            self.assertEqual((await self.timers.timer("cancel", label="Laundry")).detail, "Cancelled timers: laundry.")
            self.assertEqual((await self.timers.timer("cancel", label="Laundry")).detail, "No such timer is running.")
            osa.assert_not_called()

    async def test_cancelling_a_reminder_needs_one_clear_match_and_stops_no_timer(self):
        await self.timers.timer("set", 60, "laundry")
        with patch.object(timer, "osa", return_value="0") as osa:
            self.assertEqual((await self.timers.timer("cancel_reminder")).detail, "Ask which one.")
            osa.assert_not_called()
            self.assertIn("None by that name", (await self.timers.timer("cancel_reminder", label='Say "hi"')).detail)
            self.assertIn(r'name is "Say \"hi\"")', osa.call_args.args[0])
            osa.return_value = "2"
            self.assertIn("Nothing cancelled", (await self.timers.timer("cancel_reminder", label="Laundry")).detail)
            osa.return_value = "1"
            said = (await self.timers.timer("cancel_reminder", label="Laundry")).detail
            self.assertEqual(said, "Cancelled the Laundry reminder.")
        self.assertIn("laundry: 1 min", (await self.timers.timer("list")).detail)

    async def test_a_timer_can_ring_while_reminders_answers(self):
        await self.timers.timer("set", 60, "tea")
        ringing = asyncio.create_task(self.timers.watch())

        async def slow(_):
            self.assertEqual(self.rung, [])
            self.now += 60  # it ends only once Reminders has been asked
            while not self.rung:
                await asyncio.sleep(0.01)
            return "1"

        with patch.object(timer, "osa", side_effect=slow):
            await asyncio.wait_for(self.timers.timer("cancel_reminder", label="Bins"), 5)
        ringing.cancel()
        self.assertEqual(self.rung, ["Sir, your tea timer is done."])

    async def test_timers_are_listed_even_if_reminders_cannot_be(self):
        await self.timers.timer("set", 60, "tea")
        with patch.object(timer, "osa", side_effect=PermissionError("Allow Jarvis")):
            self.assertIn("tea: 1 min 0 s left. Reminders", (await self.timers.timer("list")).detail)


class Memory(Case):
    async def test_save_correct_and_forget_persist_across_prompts(self):
        tools = Tools([memory.memory])
        result = await tools.run("memory", {"action": "save", "topic": "  Maps ", "preference": "Prefer cycling."})
        self.assertEqual(result.status, "ok")
        self.assertIn("Prefer cycling.", prompt.system_prompt())
        self.assertEqual((self.state / memory.FILE).stat().st_mode & 0o777, 0o600)
        memory.memory("save", "maps", "Prefer walking.")
        self.assertNotIn("cycling", prompt.system_prompt())
        self.assertIn("walking", memory.memory("list").detail)
        memory.memory("forget", "Maps")
        self.assertNotIn("walking", prompt.system_prompt())

    def test_what_worked_is_noted_without_a_word(self):
        self.assertEqual(memory.memory("learn", "gym directions", "Use the Marina branch.").status, "ok")
        self.assertIn("Marina", prompt.system_prompt())
        with patch.object(memory, "ROOM", 50):
            self.assertIn("full", memory.memory("save", "maps", "Walk").detail)
        self.assertNotIn("Walk", prompt.system_prompt())

    def test_corrupt_preferences_are_preserved(self):
        path = self.state / memory.FILE
        path.write_text("[bad")
        self.assertIn("Nothing changed", memory.memory("save", "maps", "Walk").detail)
        self.assertEqual(path.read_text(), "[bad")

    def test_no_false_success_on_write_failure(self):
        with patch.object(store, "save", return_value=False):
            self.assertEqual(memory.memory("save", "maps", "Walk").status, "error")


if __name__ == "__main__":
    unittest.main()
