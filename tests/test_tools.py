"""The model's tools, with every command, device and service mocked."""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from jarvis_app import profile, store, tools
from jarvis_app.agent import deadline
from jarvis_app.agent.registry import Tools
from jarvis_app.providers import govee
from jarvis_app.tools import browser, ignore, lamp, mac, standby, t3, timer

LAMPS = [
    {"name": "Desk Lamp", "sku": "H1", "device": "AA", "kelvin": [2000, 9000]},
    {"name": "Shelf lamp", "sku": "H1", "device": "BB", "kelvin": [2000, 9000], "aliases": ["book lamp"]},
    {"name": "Floor Lamp", "sku": "H2", "device": "CC", "kelvin": [2200, 6500]},
]


def done(stdout="Done."):
    return Mock(returncode=0, stdout=stdout, stderr="")


class Case(unittest.TestCase):
    """With an empty folder of Jarvis's own, and three lamps, one of them on the LAN."""

    def setUp(self):
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "STATE", self.state))
        self.enterContext(patch.object(profile, "FILE", self.state / "profile.json"))
        store.save("lamps.json", LAMPS)
        self.enterContext(patch.object(govee, "addresses", return_value={"CC": "192.0.2.7"}))


class Loading(Case):
    def load(self):
        with patch.object(threading.Thread, "start"):  # nothing runs in the background here
            return Tools(tools.load(Mock()))

    def test_every_file_is_a_tool_unless_its_needs_are_missing(self):
        with patch("shutil.which", return_value="/bin/x"):
            self.assertEqual(
                list(self.load().functions), ["browser", "ignore", "lamp", "mac", "standby", "t3", "timer"]
            )
        store.save("lamps.json", [])
        with patch("shutil.which", return_value=None):
            self.assertEqual(list(self.load().functions), ["ignore", "mac", "standby", "timer"])

    def test_schemas_come_from_the_signatures(self):
        schemas = {s.name: s for s in self.load().schemas()}
        lamp = schemas["lamp"]
        self.assertEqual(lamp.required, ["lamp"])
        self.assertEqual(lamp.properties["lamp"]["enum"], ["desk", "shelf", "floor", "all"])
        self.assertIn("book lamp", lamp.properties["lamp"]["description"])
        self.assertIn("say", lamp.properties)
        self.assertNotIn("say", schemas["ignore"].properties)
        self.assertNotIn("title", json.dumps(lamp.properties))

    def test_bad_arguments_are_refused_before_anything_runs(self):
        loaded = self.load()
        with patch.object(govee, "change") as change:
            for args in [{"lamp": "garage"}, {"lamp": "desk", "brightness": 500}, {"lamp": "desk", "extra": 1}, {}]:
                self.assertTrue(loaded.run("lamp", args).startswith("Invalid lamp arguments"), args)
            change.assert_not_called()

    def test_ignoring_sends_him_to_sleep_with_nothing_to_say(self):
        jarvis = Mock()
        self.assertIsNone(Tools([ignore.create(jarvis)]).run("ignore", {}))
        jarvis.sleep.assert_called_once_with()

    def test_a_goodbye_is_said_once(self):
        goodbye = Tools([standby.create(Mock())])
        self.assertIsNone(goodbye.run("standby", {}))  # no reply after it
        self.assertIn("say", next(goodbye.schemas()).properties)  # so the words go here


class Own(Case):
    """The user's own files."""

    def test_a_broken_file_counts_as_none(self):
        (self.state / "lamps.json").write_text("[{")
        self.assertEqual(profile.lamps(), [])


@patch("jarvis_app.tools._cli.subprocess.run", return_value=done())
class Browser(unittest.TestCase):
    def test_page_commands_pass_through_without_a_shell(self, run):
        browser.browser(["browse", "open", "https://www.google.com/maps/dir/?api=1&destination=Central+Park"])
        browser.browser(["browse", "wait", "--text", " km"])
        browser.browser(["tabs", "activate", "tab-3"])
        self.assertEqual(run.call_args_list[0].args[0][:3], ["ardia", "browse", "open"])
        self.assertTrue(all(c.args[0][0] == "ardia" and "shell" not in c.kwargs for c in run.call_args_list))

    def test_a_page_command_without_browse_still_runs(self, run):
        browser.browser(["open", "https://www.google.com/maps/dir/?api=1&destination=Central+Park"])
        self.assertEqual(run.call_args.args[0][:3], ["ardia", "browse", "open"])

    def test_scripts_and_local_files_are_refused(self, run):
        for args in (["browse", "eval", "document.cookie"], ["browse", "cookies"], ["tabs", "open", "file:///etc"]):
            self.assertIn("Refused", browser.browser(args))
        run.assert_not_called()


@patch("jarvis_app.tools._cli.subprocess.run", return_value=done())
class Mac(unittest.TestCase):
    def test_web_links_open_in_the_default_browser(self, run):
        mac.mac(["open", "example.org"])
        self.assertEqual(run.call_args.args[0], ["open", "https://example.org"])
        self.assertIn("only", mac.mac(["open", "/Applications/Calculator.app"]))

    def test_scripts_that_could_do_harm_are_refused(self, run):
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
            self.assertIn("Refused", mac.mac(["osascript", "-e", script]), script)
        run.assert_not_called()

    def test_everyday_scripts_run(self, run):
        for script in [
            "set volume output volume 50",
            'tell application "Reminders" to make new reminder with properties {name:"Read the lease file"}',
            'tell application "System Events" to click menu item "Left" of menu 1 -- the file menu',
        ]:
            mac.mac(["osascript", "-e", script])
            self.assertEqual(run.call_args.kwargs["input"], script)

    def test_shortcuts_without_file_flags(self, run):
        mac.mac(["shortcuts", "run", "Focus"])
        self.assertEqual(run.call_args.args[0], ["shortcuts", "run", "Focus"])
        self.assertIn("Refused", mac.mac(["shortcuts", "run", "Focus", "--output-path", "/tmp/x"]))

    def test_spoken_app_names_find_the_installed_app(self, run):
        apps = {"T3 Code (Nightly)": "/Applications/T3 Code (Nightly).app", "Notes": "/System/Applications/Notes.app"}
        paths = [Mock(stem=name, __str__=Mock(return_value=path)) for name, path in apps.items()]
        with patch.object(mac.Path, "is_dir", return_value=True), patch.object(mac.Path, "glob", return_value=paths):
            self.assertEqual(mac.find_app("t3 code").stem, "T3 Code (Nightly)")
            self.assertIn("Installed: Notes", mac.find_app("Spotify"))


class Lamps(Case):
    def setUp(self):
        super().setUp()
        self.post = self.enterContext(patch.object(govee, "cloud")).return_value.post
        self.post.return_value.json.return_value = {"code": 200}
        self.send = self.enterContext(patch.object(govee.socket, "socket")).return_value.__enter__.return_value.sendto
        self.lamp = lamp.create(Mock())

    def test_lamp_workers_share_the_voice_deadline(self):
        with patch.object(deadline, "time") as clock:
            clock.monotonic.return_value = 100
            with deadline.tool_budget():
                clock.monotonic.return_value += deadline.TIMEOUT - 3
                self.lamp("desk", power="on")
                self.assertEqual(self.post.call_args.kwargs["timeout"], 2)
                clock.monotonic.return_value += 4
                with self.assertRaises(TimeoutError):
                    self.lamp("floor", power="on")
                self.send.assert_not_called()

    def test_a_lan_lamp_gets_udp_packets(self):
        self.assertIn("sent over the network", self.lamp("floor", rgb=[7, 149, 233], brightness=30))
        colour, brightness = (json.loads(c.args[0])["msg"] for c in self.send.call_args_list)
        self.assertEqual(colour["data"]["color"], {"r": 7, "g": 149, "b": 233})
        self.assertEqual(brightness, {"cmd": "brightness", "data": {"value": 30}})
        self.post.assert_not_called()

    def test_a_cloud_lamp_reports_what_govee_said(self):
        self.assertIn("done", self.lamp("desk", power="on", kelvin=3000))
        capabilities = [c.kwargs["json"]["payload"]["capability"]["instance"] for c in self.post.call_args_list]
        self.assertEqual(capabilities, ["powerSwitch", "colorTemperatureK"])
        self.post.return_value.json.return_value = {"code": 400}
        self.assertIn("Desk Lamp: Govee refused", self.lamp("desk", power="off"))

    def test_all_reaches_every_lamp_and_clamps_each(self):
        self.lamp("all", kelvin=8000)
        self.assertEqual(json.loads(self.send.call_args.args[0])["msg"]["data"]["colorTemInKelvin"], 6500)
        self.assertEqual(self.post.call_count, 2)
        self.assertIn("Choose", self.lamp("floor", rgb=[1, 2, 3], kelvin=5000))


class Scan(unittest.TestCase):
    def test_a_request_never_waits_for_one(self):
        with patch.object(govee, "scan", side_effect=lambda: time.sleep(0.2) or {"CC": "192.0.2.7"}) as scan:
            with patch.object(govee, "_scanned", None), patch.object(govee, "_lan", {}):
                self.assertEqual(govee.addresses(), {})
                time.sleep(0.4)
                self.assertEqual(govee.addresses(), {"CC": "192.0.2.7"})
        scan.assert_called_once()


class T3(Case):
    def setUp(self):
        super().setUp()
        self.tasks = t3.Tasks()

    @patch.object(t3, "cli", return_value={"threadId": "thread-1"})
    def test_start_submits_once_and_follows_the_thread(self, cli):
        self.assertIn("thread-1", self.tasks.t3("start", text="Find a dentist near home"))
        cli.assert_called_once()
        self.assertNotIn("--model", cli.call_args.args)  # T3's default
        self.assertIn("Ask me in T3 before an order", cli.call_args.kwargs["message"])
        self.assertEqual(t3.Tasks().threads["thread-1"]["state"], "running")  # still known after a restart
        with patch.object(t3, "status", return_value=("running", "")) as status:
            self.tasks.t3("show")  # no thread: the one last started or sent to
        status.assert_called_once_with("thread-1")

    @patch.object(t3, "cli", return_value={"threadId": "thread-1"})
    def test_a_thread_he_didnt_start_gets_the_rules_once(self, cli):
        for expected in (t3.RULES, t3.SAME_RULES):
            self.tasks.t3("send", text="Sooner, please", thread="mine")
            self.assertEqual(cli.call_args.kwargs["message"], f"{expected}\nSooner, please")

    def test_without_a_default_model_it_uses_the_last_one(self):
        def cli(command, *args, message=""):
            if command == "list":
                return [{"updatedAt": "1", "providerInstanceId": "old", "model": "older"},
                        {"updatedAt": "2", "providerInstanceId": "codex", "model": "gpt-9"}]  # fmt: skip
            if "--model" not in args:
                raise RuntimeError("Pass modelSelection: the project has no default model.")
            return {"threadId": " ".join(args[:4])}

        with patch.object(t3, "cli", side_effect=cli):
            self.assertIn("--provider codex --model gpt-9", self.tasks.t3("start", text="Hi"))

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

    def test_stopping_says_what_t3_says_and_isnt_reported_again(self):
        self.tasks.threads = {"a": {"task": "A", "state": "running"}}
        with patch.object(t3, "stop", return_value="interrupted") as stop, patch.object(t3, "status") as status:
            self.assertIn("now interrupted", self.tasks.t3("stop"))
            stop.assert_called_once_with("a")
            self.assertEqual(self.tasks.check(), [])
            status.assert_not_called()
        with patch.object(t3, "run", return_value=Mock(returncode=1, stderr="T3 isn't running")):
            with self.assertRaisesRegex(RuntimeError, "isn't running"):  # the model hears it failed
                self.tasks.t3("stop")

    def test_finished_work_is_reported_once_and_a_failed_check_loses_nothing(self):
        self.tasks.threads = {n: {"task": n.upper(), "state": "running"} for n in "abc"}
        results = {"a": RuntimeError("offline"), "b": ("completed", "Booked for 3 pm."), "c": ("rolled_back", "")}

        def status(thread):
            if isinstance(results[thread], Exception):
                raise results[thread]
            return results[thread]

        with patch.object(t3, "status", side_effect=status) as asked:
            self.assertEqual(
                self.tasks.check(), ["Task: B. State: completed. Booked for 3 pm.", "Task: C. State: rolled_back. "]
            )
            self.assertEqual(self.tasks.check(), [])
            self.assertEqual(asked.call_count, 4)  # finished ones aren't asked about again
            results["a"] = (t3.ASKING, "Which day?")
            self.assertEqual(self.tasks.check(), ["Task: A. State: waiting for your answer. Which day?"])
            results["a"] = ("completed", "Booked.")
            self.assertEqual(self.tasks.check(), ["Task: A. State: completed. Booked."])


class Timer(Case):
    def setUp(self):
        super().setUp()
        self.rung = []
        self.now = 1000.0
        self.enterContext(patch.object(timer.time, "time", side_effect=lambda: self.now))
        self.timers = timer.Timers(self.rung.append)

    def test_a_timer_rings_once_with_its_name(self):
        self.assertEqual(self.timers.timer("set", 60, "Pasta timer"), "pasta timer set.")
        self.now += 59
        self.timers.check()
        self.assertEqual(self.rung, [])
        self.now += 1
        self.timers.check()
        self.timers.check()
        self.assertEqual(self.rung, ["Sir, your pasta timer is done."])
        self.assertEqual(self.timers.timer("list"), "No timers.")

    def test_a_restart_keeps_them(self):
        self.timers.timer("set", 60, "tea")
        self.timers.timer("set", 600, "pasta")
        self.now += 180
        later = timer.Timers(self.rung.append)
        later.check()
        self.assertEqual(self.rung, ["Sir, your tea timer finished 2 min 0 s ago."])
        self.assertEqual(later.timer("list"), "pasta: 7 min 0 s left.")

    def test_one_without_a_label_is_named_by_its_length(self):
        self.timers.timer("set", 600)
        self.timers.timer("set", 90)
        self.assertEqual(self.timers.timer("list"), "10-minute: 10 min 0 s left. 90-second: 1 min 30 s left.")
        self.assertEqual(self.timers.timer("cancel", label="10-Minute"), "Cancelled: 10-minute.")
        self.assertEqual(self.timers.timer("cancel"), "Cancelled: 90-second.")
        self.assertEqual(self.timers.timer("cancel"), "No such timer running.")

    def test_its_arguments_are_checked(self):
        checked = Tools([self.timers.timer])
        self.assertTrue(checked.run("timer", {"action": "set", "seconds": -5}).startswith("Invalid timer arguments"))
        self.assertEqual(checked.run("timer", {"action": "set"}), "Ask how long the timer should be.")


if __name__ == "__main__":
    unittest.main()
