"""Drive the live loop without a model, screen input or the real task folders."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from wingman import lib, loop


def action(name, **args):
    return "call", {"id": name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "README.md").write_text("# test")
        self.enterContext(patch.object(loop, "LOGS", self.folder))
        self.enterContext(patch.object(lib, "HOME", self.folder))
        self.enterContext(patch.object(loop, "commit"))
        self.enterContext(patch.object(lib, "release_all"))
        self.session = loop.Loop("test", self.folder)
        self.enterContext(patch.object(self.session, "context", side_effect=lambda request: request))

    def run_task(self, initial):
        self.turns = []

        def stream(model, msgs, tools):
            self.turns.append(msgs)
            if len(self.turns) == 1:
                yield from initial()
            yield action("finish", summary="corrected")

        with patch.object(loop, "stream", stream):
            return self.session.run("first request")

    def test_pending_call_waits_for_spoken_correction(self):
        def correction():
            self.session.send("use the other one")
            self.session.voice_idle.set()

        def pending():
            self.session.voice_idle.clear()
            timer = threading.Timer(.1, correction)
            self.addCleanup(timer.cancel)
            timer.start()
            yield action("finish", summary="stale")

        self.assertEqual(self.run_task(pending), "corrected")

    def test_correction_during_blocked_stream(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def blocked():
            yield "preview", "draft"
            release.wait(3)
            yield action("finish", summary="stale")

        def redirect(event):
            if event["kind"] == "preview":
                self.session.send("change course")

        self.session.log.listeners.append(redirect)
        start = time.monotonic()
        self.assertEqual(self.run_task(blocked), "corrected")
        self.assertLess(time.monotonic() - start, 1)
        self.assertIn("change course", self.turns[1][-1]["content"])
        self.assertNotIn("draft", self.session.log.path.read_text())

    def test_partial_typing_skips_later_tools_and_keeps_history(self):
        chars = []

        def typed(event, length, char):
            chars.append(char)
            if len(chars) == 1:
                self.session.send("packing list instead")

        def first():
            yield action("type", text="shopping list")
            yield action("finish", summary="stale")

        with patch.object(lib, "_target", return_value=12), patch.object(lib, "human_idle", return_value=5), \
                patch.object(lib.Quartz, "CGEventCreateKeyboardEvent"), \
                patch.object(lib.Quartz, "CGEventKeyboardSetUnicodeString", side_effect=typed), \
                patch.object(lib.Quartz, "CGEventPostToPid"):
            self.assertEqual(self.run_task(first), "corrected")
        self.assertEqual(chars, ["s", "s"])  # key down and up
        history = self.turns[1]
        self.assertEqual([m["tool_call_id"] for m in history if m["role"] == "tool"], ["type"])
        self.assertIn("packing list instead", history[-1]["content"])

    def test_stop_long_hold_releases_key_and_allows_restart(self):
        def first():
            yield action("keys", keys=["a:4", "b"])

        with patch.object(lib, "key_down", side_effect=lambda *args: self.session.stop()), \
                patch.object(lib, "key_up") as up:
            start = time.monotonic()
            self.assertEqual(self.run_task(first), "Stopped.")
            self.assertLess(time.monotonic() - start, 1)
            up.assert_called_once_with("a", None)
        self.assertEqual(self.run_task(lambda: ()), "corrected")

    def test_resume_requires_explicit_request_and_preserves_latest_correction(self):
        task = self.folder / "delivery"
        task.mkdir()
        self.enterContext(patch.object(loop, "TASKS", self.folder))
        events = [
            dict(kind="request", initial=True, text="finish route", t=1),
            dict(kind="checkpoint", task="delivery", program="move.py", report="reached gate", t=131),
            dict(kind="request", text="change destination", t=132),
        ]
        prior = self.folder / "001.jsonl"
        prior.write_text("".join(json.dumps(e) + "\n" for e in events) + "{")
        (self.folder / "002.jsonl").write_text('{"kind":"state","t":150}\n')
        self.session.resume_offer()
        self.assertNotIn("finish route", str(self.session.msgs))
        self.assertEqual(self.session.resume_request("other task"), "other task")
        self.assertEqual(self.session.resume_request("resume"), "resume")
        self.session.resume_offer()
        request = self.session.resume_request("Resume.")
        self.assertEqual(self.session.folder, task)
        for word in ("finish route", "change destination", "reached gate", "move.py"):
            self.assertIn(word, request)
        prior.write_text("".join(json.dumps(e) + "\n" for e in events + [dict(kind="finish", t=133)]))
        self.session.resume_offer()
        self.assertIsNone(self.session.resume)

    def test_forced_controller_exit_releases_only_its_held_key(self):
        (self.folder / "held.py").write_text(
            "from wingman import lib\nimport time\n"
            "lib._post_key = lambda *args: None\nlib.wait_for_khang = lambda *args: None\n"
            "lib.key_down('a', 321)\nlib.key_down('right', 321)\nlib.key_up('a', 321)\n"
            "lib.report(ready=True)\ntime.sleep(10)")
        self.session.tool("start_program", {"file": "held.py"})
        with patch.object(lib, "_post_key") as post:
            try:
                self.assertTrue(self.session.program.events.get(timeout=5)["ready"])
                start = time.monotonic()
                self.session.stop()
                self.assertLess(time.monotonic() - start, .25)
                post.assert_called_once_with("right", False, 321)
            finally:
                self.session.stop_program()
            post.assert_called_once_with("right", False, 321)

    def test_stalled_controller_releases_input_and_records_reason(self):
        (self.folder / "run.py").write_text(
            "import time, json\nfor i in range(100):\n"
            " print(json.dumps(dict(progress=9, attempts=i)))\n time.sleep(.02)\n")
        self.session.tool("start_program", {"file": "run.py"})
        self.addCleanup(self.session.stop_program)
        with patch.object(lib, "release_child_keys") as release:
            result, _ = self.session.tool("wait", {"seconds": 2, "quiet": 1, "stall": .15})
            release.assert_called_once()
        report = json.loads(result)
        self.assertIn("stalled", report["why"])
        self.assertIsNone(self.session.program)
        self.assertGreater(report["reports"][-1]["attempts"], 1)
        self.assertEqual(json.loads((self.folder / "runs.jsonl").read_text())["reason"], report["why"])

    def test_controller_progress_resets_stall_timer(self):
        (self.folder / "run.py").write_text(
            "import time, json\nfor i in range(10):\n"
            " print(json.dumps(dict(progress=i)))\n time.sleep(.04)\n"
            "print(json.dumps(dict(final=True,score=10)))\n")
        self.session.tool("start_program", {"file": "run.py"})
        self.addCleanup(self.session.stop_program)
        result = json.loads(self.session.wait(3, 1, stall=.25))
        self.assertEqual(result["run"]["exit"], 0)
        self.assertEqual(result["run"]["final"]["score"], 10)

    def test_correction_interrupts_program_and_records_once(self):
        (self.folder / "run.py").write_text("import time; time.sleep(10)")
        programs = []

        def redirect(event):
            if event.get("name") == "wait" and event["kind"] == "tool":
                programs.append(self.session.program.proc)
                threading.Timer(0.1, self.session.send, args=["new instructions"]).start()

        def first():
            yield action("start_program", file="run.py")
            yield action("wait", seconds=6)
            yield action("finish", summary="stale")

        self.session.log.listeners.append(redirect)
        start = time.monotonic()
        self.assertEqual(self.run_task(first), "corrected")
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(programs[0].poll(), -9)
        self.assertEqual(json.loads((self.folder / "runs.jsonl").read_text())["exit"], -9)
        self.assertIn("run.py stopped", self.turns[1][-1]["content"])

    def test_shell_correction_kills_process_group(self):
        def first():
            yield action("shell", cmd="sleep 6 & wait")

        def redirect(event):
            if event.get("name") == "shell" and event["kind"] == "tool":
                threading.Timer(0.1, self.session.send, args=["new instructions"]).start()

        self.session.log.listeners.append(redirect)
        start = time.monotonic()
        self.assertEqual(self.run_task(first), "corrected")
        self.assertLess(time.monotonic() - start, 1)
        self.assertIsNone(self.session.shell_proc)
        self.assertIn("Interrupted", next(m["content"] for m in self.turns[1] if m["role"] == "tool"))

    def test_watch_and_answer_consume_input(self):
        def respond(event):
            if event.get("value") == "watching":
                self.session.send("click here")
                self.session.send("Done.")
            if event.get("value") == "waiting":
                self.session.send("yes")

        self.session.log.listeners.append(respond)
        with patch("wingman.watch.Watch") as watch:
            watch.return_value.stop.return_value = {"frames": []}
            result, _ = self.session.tool("watch_me", {})
            self.assertIn('"narration": ["click here"]', result)
        self.assertEqual(self.session.tool("say", {"text": "Ready?", "reply": True}), ("Khang: yes", None))
        self.assertTrue(self.session.inbox.empty())

    def test_output_limit_preserves_completed_input(self):
        def first():
            yield action("type", text="once")
            raise loop.OutputLimit()

        with patch.object(lib, "type_text") as typed:
            self.assertEqual(self.run_task(first), "corrected")
        typed.assert_called_once_with("once")
        self.assertIn("shorter steps", self.turns[1][-1]["content"])
        self.assertIn("typed", [m["content"] for m in self.turns[1] if m["role"] == "tool"])

    def test_network_failure_after_action_never_replays_it(self):
        def broken():
            yield action("say", text="once")
            raise RuntimeError("model call failed: disconnected")

        self.assertEqual(self.run_task(broken), "corrected")
        self.assertIn("said", [m.get("content") for m in self.turns[1] if m["role"] == "tool"])

    def test_direct_answer_finishes_without_second_model_call(self):
        reply = {"role": "assistant", "content": "The answer is 42."}
        with patch.object(loop, "stream", return_value=iter([("done", reply)])) as stream:
            self.assertEqual(self.session.run("answer directly"), reply["content"])
            stream.assert_called_once()

    def test_stop_between_dequeue_and_start(self):
        self.session.send("stale")
        generation, request = self.session.inbox.get()
        self.session.stop()
        with patch.object(loop, "stream") as stream:
            self.assertEqual(self.session.run(request, generation=generation), "Stopped.")
            stream.assert_not_called()

    def test_turning_off_pictures_filters_old_context(self):
        messages = self.session.msgs + [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "old"}}]}]
        with patch.object(lib, "pictures_allowed", return_value=False):
            self.assertNotIn("image_url", json.dumps(self.session._trim(messages)))

    def test_status_question_leaves_active_program_running(self):
        with patch.object(self.session, "program") as program:
            program.proc.poll.return_value = None
            program.file = "learn.py"
            program.started = time.time()
            program.reports = [{"score": 11}]
            self.session.send("How are you doing?")
            self.assertTrue(self.session.inbox.empty())
            self.assertIn("11", self.session.log.events[-1]["text"])

    def test_immediate_restart_after_stop_during_question(self):
        waiting = threading.Event()
        self.session.log.listeners.append(lambda event: waiting.set() if event.get("value") == "waiting" else None)

        def question():
            yield action("say", text="Ready?", reply=True)

        result = []
        thread = threading.Thread(target=lambda: result.append(self.run_task(question)), daemon=True)
        thread.start()
        self.assertTrue(waiting.wait(1))
        self.session.stop()
        self.session.send("new task")
        thread.join(1)
        self.assertEqual(result, ["Stopped."])
        self.assertEqual(self.session.heard(), ["new task"])

    def test_front_capture_respects_picture_setting(self):
        with patch.object(lib, "pictures_allowed", return_value=False), patch.object(lib, "front_window") as front:
            self.assertEqual(self.session.request_content("On this screen, pick blue", "context"), "context")
            front.assert_not_called()

    def test_changed_window_blocks_input_from_old_observation(self):
        self.session.observed_window = {"id": 9}
        with patch.object(lib, "window", return_value={"id": 10}), patch.object(lib, "click") as click:
            with self.assertRaisesRegex(RuntimeError, "observed window"):
                self.session.tool("click", {"x": 100, "y": 90})
            click.assert_not_called()

    def test_looking_and_empty_input_do_not_count_as_desktop_actions(self):
        def first():
            yield action("look")
            yield action("type", text="")
            yield action("keys", keys=[])
            yield action("type", text="hello")
            yield action("type", text="again")

        with patch.object(self.session, "observe", return_value=("image", None)), patch.object(lib, "type_text"):
            self.run_task(first)
        times = [e for e in self.session.log.events if e["kind"] == "latency"]
        self.assertEqual([e["tool"] for e in times], ["type"])
        results = [e["name"] for e in self.session.log.events[:self.session.log.events.index(times[0])]
                   if e["kind"] == "result"]
        self.assertEqual(results, ["look", "type", "keys"])

    def test_failed_followup_preserves_completed_action(self):
        def first():
            yield action("type", text="once", observe=True)

        with patch.object(lib, "type_text") as type_text, patch.object(self.session, "observe", side_effect=RuntimeError("missing")):
            self.run_task(first)
        type_text.assert_called_once_with("once")
        result = next(m["content"] for m in self.session.msgs if m["role"] == "tool")
        self.assertIn("Action completed", result)
