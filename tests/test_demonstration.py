"""Watch how I do it (live/demonstration.py): the phrases, the two states (CLEAN until your first entry, then only
what you did), typing told as a kind, the address bar's one kept literal, password fields, pastes and fills, what it
keeps, and the session around it. The reviewer's leak probes are tests here, and a property test types random text
and echoes it everywhere after entry: none of it may come out."""

from __future__ import annotations

import json
import random
import threading
import time

import pytest

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman.author import GENERALIZE_SYSTEM, SHOWN_REPLY_SYSTEM, SHOWN_SYSTEM
from wingman.control import ESC_KEYCODE, Control
from wingman.executor import KEYCODES, MODIFIER_FLAGS
from wingman.lessons import SHOWN, TOLD, LessonStore, RunFacts, format_summary, summary
from wingman.live import demonstration as demo
from wingman.live.demonstration import (Recorder, Shown, anchors, ends, lines, macro_steps, reduce_url, starts,
                                        template_lesson, template_readback, typed_kind, understood)
from wingman.live.protocol import LiveContext
from wingman.live import events as ev
from wingman.live.face import Face
from wingman.perception import Element, Observation
from wingman.skills import SkillStore

CMD, SHIFT = MODIFIER_FLAGS["Command"], MODIFIER_FLAGS["Shift"]
CHROME = 42
SECRET = "hunter2-secret"
# Shaped values are built at run time, so this file holds no email-, card- or phone-shaped text of its own.
AT = "@"
KIM, ANN, JANE, JANE_PRIVATE, JOHN = ("kim" + AT + "acme.io", "ann" + AT + "x.comm", "jane.doe" + AT + "corp.example",
                                      "jane.private" + AT + "corp.example", "john.smith" + AT + "mail.example")
CARD = " ".join(["4111"] + ["1111"] * 3)
CARD_NBSP = "\u00a0".join(["4242"] * 4)
PHONE, PHONE_SHOWN, PHONE_E164 = "555" + "123" + "4567", "(555) " + "123-" + "4567", "+1" + "415" + "555" + "0100"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def el(role, label, value="", x=0, y=0, w=100, h=20, secure=False, editable=False):
    return Element(0, role, label, value, x, y, w, h, secure=secure, editable=editable)


BODY = Element(0, "AXWebArea", "", "", 0, 0, 1, 1, interactive=False)  # the focus on the page itself: not a field


class FakeProbe:
    """The desktop as the recorder reads it: per pid, a window and its title; the focused element; which elements lie
    inside the page; which menu items paste."""

    def __init__(self):
        self.screens: dict[int, Observation] = {}
        self.titles: dict[int, str] = {}
        self.front = CHROME
        self.focus: tuple = (BODY, CHROME)
        self.reads = 0
        self.gate: threading.Event | None = None  # set: a read waits for it (an app slow to answer)
        self.in_page_labels = {"Email", "Password", "Message", "Card number", "Search"}
        self.paste_labels = {"Paste", "Paste and Match Style", "Coller"}

    def window(self, pid, app, title, elements):
        for i, e in enumerate(elements, start=1):
            e.id = i
        self.screens[pid] = Observation(app, elements, pid=pid, page=True)
        self.titles[pid] = title

    def element_at(self, x, y, deadline=None):
        if self.gate is not None:
            self.gate.wait(2)
        obs = self.screens.get(self.front)
        return (obs.element_at(x, y) if obs is not None else None), self.front

    def focused(self, deadline=None):
        if self.gate is not None:
            self.gate.wait(2)
        return self.focus

    def where(self, pid, near=None, budget=None):
        obs = self.screens[pid]
        address = next((e.value for e in obs.elements if e.label == "Address and search bar"), "")
        return obs.app, self.titles.get(pid, ""), f"https://{address}?session=SECRETTOKEN#top" if address else ""

    def in_page(self, e, deadline=None):
        return e.label in self.in_page_labels

    def content(self, e, deadline=None):
        return len(e.value)

    def pastes(self, e, deadline=None):
        return e.label in self.paste_labels

    def read(self, pid):
        self.reads += 1
        return self.screens[pid]

    def title(self, pid):
        return self.titles.get(pid, "")


def chrome(probe, url="example.com/start", extra=(), title="Start page"):
    probe.window(CHROME, "Google Chrome", title, [
        el("AXTextField", "Address and search bar", url, 0, 0, 600, 30), el("AXButton", "Sign in", x=0, y=100),
        el("AXTextField", "Email", x=0, y=200), el("AXTextField", "Password", "•••", x=0, y=300, secure=True),
        el("AXButton", "Next", x=0, y=400), el("AXButton", "Next", x=200, y=400), *extra])


def key(code_name, chars="", flags=0):
    return {"kind": "key", "keycode": KEYCODES[code_name], "chars": chars, "flags": flags}


def typed(text):
    return [{"kind": "key", "keycode": KEYCODES.get(c.lower(), 0), "chars": c,
             "flags": SHIFT if c.isupper() else 0} for c in text]


def click(x, y, clicks=1, right=False):
    return {"kind": "click", "x": x, "y": y, "clicks": clicks, "right": right}


def recorder(probe=None, clock=None, own=frozenset(), request=""):
    probe = probe or FakeProbe()
    if CHROME not in probe.screens:
        chrome(probe)
    clock = clock or Clock()
    rec = Recorder(probe, clock, own, request=request)
    rec.look(CHROME)
    return rec, probe, clock


def feed(rec, *events):
    for e in events:
        rec.feed(e)
    rec.pump()


def settle(rec, clock):
    clock.now += demo.SETTLE_S + 0.1
    rec.pump()


def everything(steps) -> str:
    """All a demonstration's record carries, as one text."""
    return "\n".join([*lines(steps), json.dumps([s.record() for s in steps], ensure_ascii=False),
                      template_readback(steps) if demo.acts(steps) else "", template_lesson(steps, "Chrome", ""),
                      json.dumps(macro_steps(steps), ensure_ascii=False)])


# ---------------------------------------------------------------------------------------------- phrases


@pytest.mark.parametrize("text", ["watch me", "Watch me.", "let me show you", "Let me show you how.",
                                  "okay, let me show you how to do it", "watch how I do it", "No, watch me!",
                                  "I'll show you", "wait, let me show you", "please watch what I do"])
def test_start_phrases(text):
    assert starts(text)


@pytest.mark.parametrize("text", ["watch me play this game and tell me who wins", "show me the weather",
                                  "let me know when it finishes", "watch the download", "open youtube", "done"])
def test_requests_that_only_mention_watching_or_showing_do_not_start_it(text):
    assert not starts(text)


@pytest.mark.parametrize("text", ["done", "Done.", "I'm done", "that's it", "That’s all.", "your turn",
                                  "ok, your turn", "now you try", "stop watching", "resume", "continue", "all done"])
def test_end_phrases(text):
    assert ends(text)


@pytest.mark.parametrize("text", ["click done", "now click the green box", "is it done?", "stop"])
def test_narration_is_not_an_end(text):
    assert not ends(text)


# ---------------------------------------------------------------------------------------------- CLEAN


def test_while_clean_a_click_is_named_with_its_window_page_and_twin():
    rec, probe, _ = recorder()
    feed(rec, click(250, 410))
    [step] = rec.finish()
    assert (step.kind, step.app, step.window, step.site) == ("click", "Google Chrome", "start page", "example.com")
    assert step.phrase() == "clicked Button 'Next'" and step.clean
    assert step.target == {"role": "AXButton", "label": "Next", "index": 1}  # the second of two "Next" buttons


def test_while_clean_what_changed_may_name_new_labels():
    rec, probe, clock = recorder()
    feed(rec, click(10, 105))
    chrome(probe, "example.com/welcome", [el("AXStaticText", "Welcome", x=0, y=500)])
    settle(rec, clock)
    assert rec.finish()[0].changed == "now on example.com; shows 'Welcome'"


@pytest.mark.parametrize("entry", [
    [click(10, 205)],                                      # a click into a text field
    [key("tab", "\t")],                                    # Tab, which may land in one
    typed("a"),                                            # a printable key
    [{**key("p"), "chars": "", "secure_input": True}],     # secure input on
    [key("v", "v", CMD)],                                  # a paste
    [{"kind": "drag", "x": 10, "y": 10}],                  # a drag (and drop)
])
def test_your_own_entry_ends_clean(entry):
    rec, probe, _ = recorder()
    feed(rec, *entry)
    assert not rec.clean


def test_the_focus_seen_in_a_field_at_a_read_is_an_entry_whoever_put_it_there():
    rec, probe, clock = recorder()
    chrome(probe, extra=[el("AXButton", "Shown later", x=0, y=500)])
    settle_read = rec.look(CHROME)
    assert settle_read is not None and "Shown later" in rec.clean_labels  # appeared with the focus on the page
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)  # the page put the focus in Email
    chrome(probe, extra=[el("AXButton", "Appeared while focused", x=0, y=550)])
    rec.look(CHROME)
    assert not rec.clean and "Appeared while focused" not in rec.clean_labels


def test_a_suggestion_list_under_an_autofocused_field_is_never_named_anywhere(tmp_path):
    """Autofocus does not end CLEAN, but what appears while the focus is in a text field is never clean: a
    suggestion list appears with no action of his, he clicks a suggestion."""
    sess, brain, logs, probe, _, events = watched(tmp_path)
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)  # autofocused Email
    sess.submit_text("watch me")
    sess.tick(0)
    chrome(probe, "", [el("AXStaticText", "New Tab", x=0, y=600),
                       el("AXMenuItem", JANE_PRIVATE, x=0, y=230)])
    sess.clock.sleep(1.0)
    sess.demo.recorder.look(CHROME)
    show(sess, click(10, 235))
    sess.clock.sleep(1.0)
    sess.tick(0)
    sess.submit_text("done")
    run_until_idle(sess)
    files = "".join(p.read_text(errors="ignore") for p in tmp_path.rglob("*") if p.is_file())
    out = "\n".join(logs) + files + json.dumps(events, default=str)
    assert "jane.private" not in out and "corp.example" not in out
    assert any("clicked an unnamed MenuItem" in line or "MenuItem from the top" in line for line in out.split("\n"))


def test_the_site_is_the_pages_own_host_not_one_cut_down():
    rec, probe, _ = recorder()
    chrome(probe, "user-8f3a.github.io/notes")
    rec.look(CHROME)
    feed(rec, click(10, 105))
    assert rec.finish()[0].site == "user-8f3a.github.io"


def test_a_page_that_changes_by_itself_does_not_end_clean():
    rec, probe, clock = recorder()
    chrome(probe, extra=[el("AXStaticText", "Loaded", x=0, y=500)])
    settle(rec, clock)
    feed(rec, click(10, 105))
    assert rec.clean


# ---------------------------------------------------------------------------------------------- AFTER-ENTRY


def test_after_entry_only_a_control_with_a_clean_label_is_named_and_the_rest_by_place():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *typed("Project Falcon"), key("tab", "\t"))
    chrome(probe, extra=[el("AXButton", "Project Falcon", x=500, y=700), el("AXRow", "Falcon budget", x=0, y=800),
                         el("AXRow", "Falcon staff", x=0, y=830)])
    settle(rec, clock)
    feed(rec, click(10, 405), click(510, 705), click(10, 835), click(10, 205))
    steps = rec.finish()
    assert [s.phrase() for s in steps[2:]] == ["clicked Button 'Next'", "clicked the fourth Button from the top",
                                               "clicked the second Row from the top",
                                               "clicked TextField 'Email'"]  # a field: its clean label, as typing
    assert "Falcon" not in everything(steps)


def test_after_entry_what_changed_is_a_kind_only():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *typed("abc"), key("return", "\r"))
    chrome(probe, title="Renamed", extra=[el("AXStaticText", "abc was saved", x=0, y=600)])
    settle(rec, clock)
    feed(rec, click(10, 105))
    chrome(probe, "example.com/next")
    settle(rec, clock)
    feed(rec, click(10, 105))
    chrome(probe, "example.com/next", extra=[el("AXRow", "r1", x=0, y=600), el("AXRow", "r2", x=0, y=630)])
    settle(rec, clock)
    assert [s.changed for s in rec.finish() if s.changed] == [
        "the window title changed", "a new page opened", "the list grew"]


def test_a_new_page_from_an_address_typed_into_the_address_bar_names_its_host():
    rec, probe, clock = recorder()
    feed(rec, key("l", "l", CMD))  # read with the focus still on the page
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, *typed("humanbenchmark.com/tests/reactiontime"), key("return", "\r"))
    chrome(probe, "humanbenchmark.com/tests/reactiontime", title="Reaction Time Test")
    settle(rec, clock)
    steps = rec.finish()
    assert lines(steps) == [
        "1. pressed 'cmd+L' in Google Chrome (example.com)",
        "2. typed 'humanbenchmark.com/tests/reactiontime' into TextField 'Address and search bar'",
        "3. pressed 'Return' -> after steps 1-3: a new page opened on humanbenchmark.com"]
    assert steps[-1].reached == "humanbenchmark.com" and "Reaction" not in everything(steps)


def test_no_title_or_address_is_stored_after_entry():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *typed("abc"), key("tab", "\t"))
    chrome(probe, "example.com/private/thing", title="Private thing")
    feed(rec, click(10, 105))
    step = rec.finish()[-1]
    assert (step.window, step.site) == ("", "")


# ---------------------------------------------------------------------------------------------- typing


@pytest.mark.parametrize("text,kind", [(KIM, "an email address"), (CARD, "a card number"),
                                       ("482913", "a code"), ("12/31/2026", "a date"), ("groceries", "a word"),
                                       ("meet me at nine", "some text"), ("1234", "a number"),
                                       ("intranet.example.com/hr", "an address")])
def test_typing_is_told_as_a_kind_of_thing(text, kind):
    assert typed_kind(text) == kind


def test_typing_is_one_step_per_field_told_as_its_kind_and_the_field():
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *typed(ANN), key("delete"), key("tab", "\t"))
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, *typed("best pizza near me"), key("return", "\r"))
    steps = rec.finish()
    assert [s.phrase() for s in steps] == ["typed an email address into TextField 'Email'", "pressed 'Tab'",
                                           "typed a search into TextField 'Address and search bar'",
                                           "pressed 'Return'"]
    assert "pizza" not in everything(steps) and rec._literal == ""


def test_after_entry_a_field_whose_label_was_never_seen_while_clean_is_told_by_its_role():
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *typed("hello"), key("tab", "\t"))
    probe.focus = (el("AXTextArea", "Reply to Jane Doe", x=0, y=900), CHROME)
    feed(rec, *typed("hi there"), key("tab", "\t"))
    steps = rec.finish()
    assert steps[2].phrase() == "typed some text into an unnamed TextArea" and "Jane" not in everything(steps)


def test_shortcuts_and_special_keys_are_keys():
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, key("l", "l", CMD), *typed("Hi"), key("tab", "\t", SHIFT), key("t", "T", CMD | SHIFT), key("escape"))
    rec.pump(final=True)
    assert [(s.kind, s.text or s.typed) for s in rec.finish()] == [
        ("key", "cmd+l"), ("type", "a search"), ("key", "shift+tab"), ("key", "cmd+shift+t"), ("key", "escape")]


# ---------------------------------------------------------------------------------------------- the address bar


@pytest.mark.parametrize("text,kept", [
    ("humanbenchmark.com/tests/reactiontime", "humanbenchmark.com/tests/reactiontime"),
    ("https://www.example.com/a/b?token=SECRET#frag", "example.com/a/b"), ("news.org", "news.org"),
    ("x.com/reset/qwertyuiop", "x.com/…"), ("venmo.com/u/janesmith", "venmo.com/…"),
    ("bank.com/transfer/to/johnsmith", "bank.com/…"), ("linkedin.com/in/jane-doe", "linkedin.com/…"),
    ("discord.gg/hTKzmak", "discord.gg/…"), ("x.co/ABCdef", "x.co/…"), ("x.com/api/v1/users", "x.com/api/…"),
    ("docs.google.com/document/d/abc", "docs.google.com/document/…"),
    ("a.com/one/two/three/four", "a.com/one/two/three/…"),
    ("https://ab12cd34ef56.ngrok.io/hook", "ngrok.io/hook"), ("bbc.co.uk/news", "bbc.co.uk/news"),
    ("secrets.py", ""), ("q3-layoffs.md", ""), ("notes.md", ""), ("John.Li", ""), ("pw.Secret12.io", ""),
    ("hunter2.de", ""), ("hello world", ""), ("https://192.168.1.5/admin", ""), ("https://user:pw" + AT + "x.com", "")])
def test_what_of_an_address_is_kept(text, kept):
    assert reduce_url(text) == kept


@pytest.mark.parametrize("app,role,label", [
    ("Google Chrome", "AXTextField", "Address and search bar"), ("Safari", "AXTextField", "Smart Search Field"),
    ("Firefox", "AXComboBox", "Search with Google or enter address"), ("Arc", "AXTextField", "Search or enter URL")])
def test_each_browsers_address_bar_is_known_in_its_toolbar(app, role, label):
    assert demo.address_bar(app, role, label, in_page=False) and not demo.address_bar(app, role, label, in_page=True)


def test_a_page_field_labelled_like_the_address_bar_inside_the_page_keeps_nothing():
    rec, probe, _ = recorder()
    fake = el("AXTextField", "Address and search bar", x=0, y=650)
    probe.in_page_labels.add("Address and search bar")
    probe.focus = (fake, CHROME)
    feed(rec, *typed("example.com/secret/path"), key("return", "\r"))
    step = rec.finish()[0]
    assert step.text == "" and step.typed == "an address" and "secret" not in everything(rec.steps)


def test_a_url_typed_into_another_field_is_not_kept():
    assert not demo.address_bar("Google Chrome", "AXTextField", "Website", False)
    assert not demo.address_bar("Google Chrome", "AXTextField", "Shipping address and search bar", False)
    assert not demo.address_bar("Notes", "AXTextField", "Address and search bar", False)


# ---------------------------------------------------------------------------------------------- password fields


def test_nothing_typed_into_a_password_field_is_kept():
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[3], CHROME)
    feed(rec, click(10, 305), *typed(SECRET), key("delete"), *typed("x"))
    steps = rec.finish()
    assert [s.phrase() for s in steps] == ["clicked the password field", "typed into a password field"]
    assert SECRET[:4] not in everything(steps)


def test_typing_under_secure_input_is_a_password_even_when_the_field_reads_as_plain():
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *[{**e, "chars": "", "secure_input": True} for e in typed(SECRET)], key("return", "\r"))
    assert [s.phrase() for s in rec.finish()] == ["typed into a password field", "pressed 'Return'"]


def test_typing_after_a_click_on_a_password_field_with_no_readable_focus_is_a_password():
    rec, probe, _ = recorder()
    probe.focus = (None, CHROME)
    feed(rec, click(10, 305), *typed(SECRET))
    assert [s.phrase() for s in rec.finish()] == ["clicked the password field", "typed into a password field"]


def test_typing_read_after_a_return_that_may_have_moved_the_focus_is_not_told_apart():
    rec, probe, _ = recorder()
    rec.start()
    probe.gate = threading.Event()
    probe.focus = (probe.screens[CHROME].elements[3], CHROME)
    for e in [*typed(SECRET), key("return", "\r")]:
        rec.feed(e)
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    probe.gate.set()
    assert rec.drain()
    steps = rec.finish()
    assert steps[0].withheld and SECRET[:4] not in everything(steps)


def test_a_key_read_too_long_after_it_was_pressed_is_unreadable():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    slow = probe.focused

    def late():
        clock.now += demo.LAG_S + 0.05
        return slow()
    probe.focused = late
    feed(rec, *typed("hello"), key("tab", "\t"))
    assert rec.finish()[0].withheld and not rec.clean


# ---------------------------------------------------------------------------------------------- pastes and fills


def test_a_paste_by_key_or_by_any_menu_item_whose_shortcut_is_v_is_a_paste_and_makes_no_macro():
    for paste in ([key("v", "v", CMD)], [click(310, 605)]):
        rec, probe, clock = recorder()
        chrome(probe, extra=[el("AXMenuItem", "Coller", x=300, y=600)])  # Paste, in French
        probe.focus = (probe.screens[CHROME].elements[2], CHROME)
        feed(rec, click(10, 205), *paste, key("tab", "\t"))
        steps = rec.finish()
        assert steps[1].kind == "paste" and rec.filled and "pasted" in macro_steps(steps)[2]
    assert steps[1].told() == "pasted"


def test_a_password_manager_fill_is_a_fill():
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, {"kind": "key", "keycode": KEYCODES["\\"], "chars": "\\", "flags": CMD})
    assert rec.finish()[0].kind == "paste" and rec.filled


def test_a_drag_is_a_fill():
    rec, probe, _ = recorder()
    feed(rec, {"kind": "drag", "x": 10, "y": 10})
    assert rec.finish()[0].kind == "drag" and rec.filled


def test_a_suggestion_picked_from_a_fields_autofill_is_never_named_and_makes_no_macro():
    """r3_more 1: an autofill suggestion clicked right after clicking the field."""
    rec, probe, clock = recorder()
    feed(rec, click(10, 205))
    chrome(probe, extra=[el("AXMenuItem", JOHN, x=0, y=230)])
    feed(rec, click(10, 235))
    settle(rec, clock)
    steps = rec.finish()
    assert "john" not in everything(steps) and rec.filled
    assert steps[1].phrase() == "clicked an unnamed MenuItem"


# ---------------------------------------------------------------------------------------------- the reviewer's probes


def echo_case(text, extra=(), extra_click=None, title=None, late=False, withheld=False, paste=False):
    """Type `text` (or paste) into Email, then have the page echo it; return the steps."""
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    if withheld:
        rec.start()
        probe.gate = threading.Event()
        for e in [*typed(text), key("return", "\r")]:
            rec.feed(e)
        probe.gate.set()
        rec.drain()
    elif paste:
        feed(rec, key("v", "v", CMD))
    else:
        feed(rec, *typed(text), key("return", "\r"))
    if late:
        settle(rec, clock)
    chrome(probe, extra=list(extra), title=title or "Start page")
    settle(rec, clock)
    if extra_click:
        feed(rec, click(*extra_click))
        settle(rec, clock)
    return rec.finish()


@pytest.mark.parametrize("name,text,echoed,kw", [
    ("chat preview", "the wire code is 7731", "wire code", {"extra": [el("AXStaticText", "You: the wire code is 77…",
                                                                         x=500, y=700)]}),
    ("cyrillic", "Иван Петров", "Иван", {"extra": [el("AXStaticText", "Иван Петров", x=500, y=700)]}),
    ("ime", "wangxiaoming", "王小明", {"extra": [el("AXStaticText", "王小明", x=500, y=700)]}),
    ("long tail", "a" * 200 + " TAILSECRETX", "TAILSECRETX", {"extra": [el("AXStaticText", "TAILSECRETX", x=500,
                                                                           y=700)]}),
    ("click typed label", "Project Falcon", "Falcon", {"extra": [el("AXButton", "Project Falcon", x=500, y=700)],
                                                       "extra_click": (510, 705)}),
    ("title ime", "wangxiaoming", "王小明", {"title": "王小明 - Google Docs"}),
    ("title prefix", "the wire code is 7731", "wire code", {"title": "Draft: the wire code is 77… - Docs"}),
    ("short", "ab", "'ab'", {"extra": [el("AXStaticText", "ab", x=500, y=700)]}),
    ("formatted", PHONE, "555", {"extra": [el("AXStaticText", PHONE_SHOWN, x=500, y=700)]}),
    ("rename", "Q3 layoffs plan", "layoffs", {"title": "Q3 layoffs plan - Google Docs", "extra_click": (10, 105)}),
    ("withheld", "meet me at 5 my passcode 48217730", "passcode", {"withheld": True, "extra": [
        el("AXStaticText", "meet me at 5 my passcode 48217730", x=0, y=700)]}),
    ("late after withheld", "my passcode 48217730", "passcode", {"withheld": True, "late": True, "extra": [
        el("AXStaticText", "Saved: my passcode 48217730", x=500, y=700)], "extra_click": (10, 105)}),
])
def test_what_the_screen_shows_after_entry_is_never_kept(name, text, echoed, kw):
    """The reviewer's r3_taint, r3_late and probe_leak reproductions."""
    out = everything(echo_case(text, **kw))
    assert echoed not in out and "1234" not in out and "7731" not in out, name


def test_late_echo_after_a_paste_is_never_kept():
    out = everything(echo_case("", paste=True, late=True, extra=[el("AXStaticText", "LEDGER QZX40TESTVALUE0001",
                                                                    x=500, y=700)], extra_click=(10, 105)))
    assert "ZX40" not in out and "LEDGER" not in out


def test_paste_and_match_style_then_the_pasted_text_shown_is_never_kept():
    rec, probe, clock = recorder()
    chrome(probe, extra=[el("AXMenuItem", "Paste and Match Style", x=0, y=600)])
    feed(rec, click(10, 605))
    chrome(probe, extra=[el("AXStaticText", "acct 99812 routing 0210", x=500, y=700)])
    settle(rec, clock)
    assert "99812" not in everything(rec.finish()) and rec.filled


def test_a_fill_then_a_greeting_shown_is_never_kept():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, {"kind": "key", "keycode": KEYCODES["\\"], "chars": "\\", "flags": CMD})
    chrome(probe, extra=[el("AXStaticText", "Welcome back, Jane Q. Doe", x=500, y=700)])
    settle(rec, clock)
    assert "Jane" not in everything(rec.finish())


ALPHABETS = {"ascii": "QXZJVWKqxzjvwk0189#%&^~ ",
             "cyrillic": "абвгдежзийклмнопрстуфхцчшщыэюяАБВГД ", "cjk": "的一是不了人我在有他这中大来上个国", "emoji": "😀🎉🔥👍🚀🌍💡 "}


def grams(text: str) -> set[str]:
    return {text[i:i + 3] for i in range(len(text) - 2)}


def echo_record(text: str, late: bool) -> str:
    half = text[len(text) // 3: 2 * len(text) // 3] or text
    echo = [el("AXStaticText", text, x=500, y=700), el("AXStaticText", half.upper(), x=500, y=730),
            el("AXButton", text[::-1][:60], x=500, y=760), el("AXMenuItem", half, x=500, y=790)]
    steps = echo_case(text, extra=echo, title=f"{half} - Docs", extra_click=(510, 765), late=late)
    for step in steps:
        step.typed = "KIND"
    return everything(steps)


@pytest.mark.fuzz
def test_property_nothing_typed_and_echoed_after_entry_comes_out():
    """Random text (1-400 characters; ASCII, Cyrillic, CJK, emoji) typed into a field and then echoed after entry,
    whole, in part, changed, late, in a title and in a label that is then clicked. Two runs with different text of
    the same kind give the same record, and no 3-character piece of what was typed is in it. The exemption (the clean
    labels and the record's own fixed words) could hide a leak, so the text is drawn to share no piece with it, and
    most strings must have run with nothing exempted."""
    vocabulary = grams(echo_record("zz", late=False)) | grams(echo_record("zz", late=True))
    unexempted = 0
    for seed in range(24):
        rng = random.Random(seed)
        alphabet = ALPHABETS[list(ALPHABETS)[seed % len(ALPHABETS)]]
        n = rng.choice([1, 2, 5, 17, 60, 200, 400])

        def draw():
            text = ""
            for _ in range(20):
                text = "".join(rng.choice(alphabet) for _ in range(n))
                if not grams(text) & vocabulary:
                    break
            return text
        a, b = draw(), draw()
        out = echo_record(a, late=seed % 2 == 0)
        assert out == echo_record(b, late=seed % 2 == 0), seed
        exempt = grams(a) & vocabulary
        unexempted += not exempt
        assert not {g for g in grams(a) - exempt if g.strip()} & grams(out), seed
    assert unexempted >= 20  # of 24


# ---------------------------------------------------------------------------------------------- reading


def test_each_event_is_read_as_it_arrives_so_a_closed_menu_still_counts():
    rec, probe, _ = recorder()
    rec.start()
    chrome(probe, extra=[el("AXMenuItem", "Insert Row Below", x=300, y=600)])
    rec.look(CHROME)
    rec.feed(click(310, 605))
    assert rec.drain()
    chrome(probe)
    assert [s.phrase() for s in rec.finish()] == ["clicked MenuItem 'Insert Row Below'"]


def test_a_click_read_after_a_later_click_was_waiting_is_unreadable_and_ends_clean():
    rec, probe, _ = recorder()
    rec.start()
    probe.gate = threading.Event()
    rec.feed(click(250, 410))
    rec.feed(click(10, 105))
    probe.gate.set()
    assert rec.drain()
    first = rec.finish()[0]
    assert (first.label, first.target) == ("", None) and not rec.clean


def test_a_where_read_past_its_budget_makes_the_event_unreadable(monkeypatch):
    rec, probe, _ = recorder()
    ticks = iter([0.0, demo.EVENT_BUDGET_S + 1])
    monkeypatch.setattr(demo.time, "monotonic", lambda: next(ticks, 99.0))
    feed(rec, click(250, 410))
    assert not rec.clean and rec.finish()[0].label == ""


def test_a_run_of_scroll_events_is_read_once():
    rec, probe, _ = recorder()
    calls = []
    probe.element_at = lambda x, y, deadline=None: calls.append((x, y)) or (None, CHROME)
    feed(rec, *[{"kind": "scroll", "x": 10, "y": 10, "dy": -1} for _ in range(20)])
    assert len(calls) == 1 and [s.dy for s in rec.finish()] == [-20]


def test_scrolls_and_double_clicks_and_wingmans_own_windows():
    rec, probe, clock = recorder()
    feed(rec, {"kind": "scroll", "x": 10, "y": 10, "dy": -3}, {"kind": "scroll", "x": 10, "y": 10, "dy": -2})
    clock.now += 3
    feed(rec, click(10, 105), click(11, 106, clicks=2))
    assert [(s.kind, s.dy) for s in rec.finish()] == [("scroll", -5), ("double_click", 0)]
    own, probe2, _ = recorder(own={CHROME})
    probe2.focus = (probe2.screens[CHROME].elements[2], CHROME)
    feed(own, click(10, 105), *typed("done"), key("return", "\r"))
    assert own.finish() == []


def test_the_buffers_are_bounded_and_losses_counted(monkeypatch):
    monkeypatch.setattr(demo, "MAX_STEPS", 3)
    rec, probe, _ = recorder()
    feed(rec, *[click(10, 105)] * 5)
    assert len(rec.finish()) == 3 and rec.dropped == 2
    monkeypatch.setattr(demo, "RAW_CAP", 2)
    rec3, _, _ = recorder(probe)
    for e in [click(10, 105)] * 4:
        rec3.feed(e)
    assert rec3.overflow == 2


def test_finishing_never_waits_on_a_stuck_reader_and_counts_what_it_missed(monkeypatch):
    monkeypatch.setattr(demo, "RAW_CAP", 3)
    rec, probe, _ = recorder()
    rec.start()
    probe.gate = threading.Event()
    monkeypatch.setattr(rec, "drain", lambda timeout=2.0: False)
    for e in [click(10, 105)] * 6:
        rec.feed(e)
    started = time.monotonic()
    rec.finish()
    probe.gate.set()
    assert time.monotonic() - started < 2.5 and rec.overflow >= 3 and rec._literal == ""


def test_a_target_is_confirmed_only_by_a_read_with_nothing_after_it_that_could_change_the_page():
    rec, probe, clock = recorder()
    feed(rec, click(10, 105), click(250, 410))  # the second right after a click: no read of its page yet
    assert rec.steps[1].unsettled
    settle(rec, clock)
    steps = rec.finish()
    assert steps[1].unsettled and "before the page could be read again" in macro_steps(steps)[2]


def test_said_while_showing_is_kept_in_order_but_is_not_a_step():
    rec, _, _ = recorder()
    feed(rec, click(10, 105))
    rec.said("now the next button")
    feed(rec, click(10, 405))
    steps = rec.finish()
    assert [s.kind for s in steps] == ["click", "said", "click"] and len(lines(steps)) == 2


def test_a_focus_read_never_asks_for_the_fields_value(monkeypatch):
    import ApplicationServices

    from wingman import perception

    asked = []

    def ax(e, attr):
        asked.append(attr)
        return {"AXRole": "AXTextField", "AXPosition": "p", "AXSize": "s", "AXDescription": "Message"}.get(attr)

    class P:
        x = y = 1.0
        width = height = 10.0

    monkeypatch.setattr(perception, "_ax", ax)
    monkeypatch.setattr(perception, "_timed", lambda e, deadline=None: e)
    monkeypatch.setattr(ApplicationServices, "AXValueGetValue", lambda v, t, n: (True, P()))
    e = perception.light_element(object())
    assert (e.role, e.label, e.value) == ("AXTextField", "Message", "") and "AXValue" not in asked


def test_a_window_read_marks_editable_regions_and_values_it_could_not_read(monkeypatch):
    """As a focus read does: inside a contenteditable is editable. A value that failed (the app did not answer) is
    unread; one the element does not have is not."""
    import ApplicationServices

    from wingman import perception

    class P:
        x = y = 1.0
        width = height = 10.0

    attrs = {"text": {"AXPosition": "p", "AXSize": "s", "AXEditableAncestor": "editor", "AXValue": -25204},
             "label": {"AXPosition": "p", "AXSize": "s", "AXTitle": "Done", "AXValue": -25212}}

    def copy(e, attr, _):
        v = attrs[e].get(attr, -25212)
        return (v, None) if isinstance(v, int) else (0, v)

    monkeypatch.setattr(ApplicationServices, "AXUIElementCopyAttributeValue", copy)
    monkeypatch.setattr(ApplicationServices, "AXUIElementIsAttributeSettable", lambda e, a, _: (0, False))
    monkeypatch.setattr(ApplicationServices, "AXValueGetValue", lambda v, t, n: (True, P()))
    text = perception._make_element("text", "AXStaticText", 1, False)
    label = perception._make_element("label", "AXStaticText", 2, False)
    assert (text.editable, text.unread) == (True, True) and (label.editable, label.unread) == (False, False)


# ---------------------------------------------------------------------------------------------- the input watcher


def test_control_hands_on_your_input_only_while_watching_and_never_wingmans_own_panel():
    c = Control(takeover_pauses=False)
    got = []
    c.observed_key(KEYCODES["a"], "a", 0, False)
    c.observe = got.append
    c.observed_key(KEYCODES["a"], "a", 0, False)
    c.observed_key(KEYCODES["b"], "b", 0, True)
    c.observed_key(KEYCODES["p"], "p", 0, False, secure=True)
    c.observed_pointer({"kind": "click", "right": False, "clicks": 1}, (5.0, 6.0), False)
    c.ui_owns = lambda pos=None: True
    c.observed_key(KEYCODES["d"], "d", 0, False)
    assert got == [{"kind": "key", "keycode": KEYCODES["a"], "chars": "a", "flags": 0},
                   {"kind": "key", "keycode": KEYCODES["p"], "chars": "", "flags": 0, "secure_input": True},
                   {"kind": "click", "right": False, "clicks": 1, "x": 5.0, "y": 6.0}]


def test_only_fn_pressed_twice_with_nothing_between_is_dictation(monkeypatch):
    """macOS's default dictation shortcut. A lone Fn (or Globe), Fn with an arrow, a click or another modifier between,
    a slow second Fn, and Wingman's own Fn are not."""
    import wingman.control as control
    now = [0.0]
    monkeypatch.setattr(control.time, "monotonic", lambda: now[0])
    c = Control(takeover_pauses=False)
    got = []
    c.observe = got.append
    fn, shift = control.FN_KEYCODE, 56

    def press(keycode=fn, at=None):
        now[0] = now[0] + 0.2 if at is None else at
        c.observed_flags(keycode, control.FN_MASK if keycode == fn else 0x02, False)
        c.observed_flags(keycode, 0, False)

    press()
    c.observed_key(KEYCODES["left"], "", control.FN_MASK, False)
    press()
    c.observed_pointer({"kind": "click", "right": False, "clicks": 1}, (5.0, 6.0), False)
    press()
    press(shift)
    press()
    press(at=now[0] + 1.5)
    assert all(e["kind"] != "dictation" for e in got)
    press()
    assert got[-1] == {"kind": "dictation"}
    press()
    assert got[-1] == {"kind": "dictation"} and sum(e["kind"] == "dictation" for e in got) == 1
    c.observed_flags(fn, control.FN_MASK, True)
    c.observed_flags(fn, control.FN_MASK, True)
    assert sum(e["kind"] == "dictation" for e in got) == 1


# ---------------------------------------------------------------------------------------------- what it keeps


def navigation():
    rec, probe, clock = recorder()
    feed(rec, key("l", "l", CMD))
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, *typed("humanbenchmark.com/tests/reactiontime"), key("return", "\r"))
    chrome(probe, "humanbenchmark.com/tests/reactiontime")
    settle(rec, clock)
    return rec.finish()


def test_the_models_lessons_are_kept_only_when_they_name_what_was_recorded():
    steps = navigation()
    reply = {"readback": "You pressed ⌘L, typed 'humanbenchmark.com/tests/reactiontime' and pressed Return.",
             "lessons": ["In Google Chrome, open 'humanbenchmark.com/tests/reactiontime' by typing it after 'cmd+L'",
                         "In Google Chrome, always make sure the page loaded", "In Google Chrome, be careful"],
             "task": "open the reaction time test"}
    u = understood(reply, steps, "Google Chrome", "example.com")
    assert u.lessons == [reply["lessons"][0]] and u.readback == reply["readback"]
    assert "humanbenchmark.com" in anchors(steps, "example.com") and "⌘l" in anchors(steps, "example.com")
    fallback = understood({"readback": "Thanks!"}, steps, "Google Chrome", "example.com")
    assert fallback.lessons == [template_lesson(steps, "Google Chrome", "example.com")]
    assert fallback.readback.startswith("You pressed ⌘L, typed 'humanbenchmark.com/tests/reactiontime'")


def test_a_long_demonstration_still_fits_in_one_lesson():
    steps = [Shown("click", app="Notes", role="AXButton", label=f"Button number {i}") for i in range(30)]
    text = template_lesson(steps, "Notes", "")
    assert text.startswith("In Notes, as the user showed: click 'Button number 0', then") and len(text) <= 220


def test_a_macro_has_clean_targets_and_every_typing_is_a_slot_from_the_request():
    rec, probe, clock = recorder(request="sign in as " + KIM)
    feed(rec, click(10, 205))
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *typed(KIM), key("tab", "\t"))
    settle(rec, clock)
    feed(rec, click(10, 105))
    todo, params, why = macro_steps(rec.finish())
    assert why == "" and params == {"email": KIM}
    assert [s["action"] for s in todo] == [{"kind": "click"}, {"kind": "type", "text": "{email}"},
                                           {"kind": "key", "keys": "tab"}, {"kind": "click"}]


def test_a_macro_needing_a_value_the_request_did_not_give_is_offered_to_the_brain_not_replayed(tmp_path):
    from wingman.skills import Skill

    store = SkillStore(tmp_path)
    target = {"role": "AXTextArea", "label": "Message", "index": 0}
    store.save(Skill(name="send_message", kind="macro", request="send the message", app="Google Chrome",
                     params={"message": ""},
                     steps=[{"action": {"kind": "type", "text": "{message}"}, "target": target}]))
    assert store.exact("send the message", "Google Chrome") is None
    assert [s.name for s in store.candidates("send the message", "Google Chrome")] == ["send_message"]


@pytest.mark.parametrize("change,why", [
    (lambda s: setattr(s[1], "secure", True), "it typed into a password field"),
    (lambda s: setattr(s[1], "clean", False), "no name to find that by again (it had none, or I did not see its name"),
    (lambda s: setattr(s[2], "pid", 99), "it went through more than one app"),
    (lambda s: s.__delitem__(slice(1, 3)), "1 steps"),
])
def test_steps_that_would_not_replay_make_no_macro(change, why):
    steps = navigation()
    change(steps)
    todo, _, said = macro_steps(steps)
    assert todo == [] and why in said


def test_a_lesson_shown_by_you_ranks_with_told_and_is_never_retired_by_runs(tmp_path):
    store = LessonStore(tmp_path)
    shown, _ = store.tell("Google Chrome", "example.com", "On example.com, press 'cmd+L' and type the address",
                          "shown: 3 steps", source=SHOWN)
    assert shown.source == SHOWN and shown.told
    for n in range(4):
        store.learn(RunFacts(run=f"bad{n}", app="Google Chrome", goal="x", success=False, shown=[shown.id]))
    assert next(l for l in store.all() if l.id == shown.id).status == "active"
    assert "shown by you" in format_summary(summary(tmp_path), tmp_path / "lessons.json")


def test_the_steps_shown_are_in_the_stable_part_of_the_step_prompt():
    ctx = LiveContext(requests=["open the reaction test"], shown="1. pressed 'cmd+L'")
    assert "THE USER JUST SHOWED YOU HOW, while you watched (do it their way):\n1. pressed 'cmd+L'" in ctx.stable_text()


def test_the_panel_says_watching_you_and_the_marker_follows_your_cursor_with_no_stop():
    face = Face(clock=lambda: 10.0)
    face.apply(ev.TaskStart(request="watch me", ts=1))
    face.apply(ev.Status(state="observing", ts=2))
    face.apply(ev.Demonstration(stage="start", ts=2))
    assert face.header() == ("observing", "Watching you")
    m = face.marker()
    assert (m.kind, m.label, m.point, m.stop) == ("observing", "Watching you", None, False)
    face.apply(ev.Demonstration(stage="end", steps=1, ts=3))
    assert face.rows[-1].text == "Watched you: 1 step"


def test_the_prompt_keeps_what_the_assistant_tried_apart_from_the_users_steps():
    from wingman.author import shown_prompt

    text = shown_prompt("On example.com", "log in", ["action 2: clicking “Sign in with Google” -> ok"],
                        ["1. clicked Link 'Use email instead'"], ["this way is faster"])
    assert "WHAT THE ASSISTANT HAD TRIED BEFORE (not the user's steps):\n- action 2: clicking 'Sign in with Google'" \
        in text and "THE USER'S STEPS:\n1. clicked Link 'Use email instead'" in text


# ---------------------------------------------------------------------------------------------- in the session


def reply_for(lessons=None, readback=None):
    def replies(system, text):
        if system == SHOWN_SYSTEM:
            said = ("You pressed ⌘L, typed 'humanbenchmark.com/tests/reactiontime' and pressed Return. I'll go "
                    "there directly next time.")
            return json.dumps({"readback": readback or said,
                               "lessons": lessons if lessons is not None else [
                                   "In Google Chrome, go to 'humanbenchmark.com/tests/reactiontime' by pressing "
                                   "'cmd+L', typing it and pressing 'Return'"],
                               "task": "open the reaction time test"})
        if system == GENERALIZE_SYSTEM:
            return json.dumps({"reusable": True, "name": "open_reaction_test", "description": "Open the reaction "
                               "time test", "params": {}})
        if system == SHOWN_REPLY_SYSTEM:
            about = "search box" in text
            return json.dumps({"about_it": about, "lesson": "In Google Chrome, use the search box instead"}
                              if about else {"about_it": False})
        return "no"
    return replies


def watched(tmp_path, passes=(), deliberate=None, **settings):
    app = FakeApp(name="Google Chrome", pid=CHROME)
    app.add("AXButton", "Search")
    sess, brain, logs = live_session(tmp_path, list(passes), app, deliberate=deliberate or FakeModel(reply_for()),
                                     **settings)
    probe = FakeProbe()
    chrome(probe, "", [el("AXStaticText", "New Tab", x=0, y=600)])
    sess.demo.probe = probe
    sess.control.tap_ok = True  # the input watcher started, as with Input Monitoring on
    statuses, events = [], []
    sess.on_status = lambda state, detail: statuses.append(state)
    sess.on_event = events.append
    return sess, brain, logs, probe, statuses, events


def show(sess, *events_):
    for e in events_:
        sess.control.observe(e)
        assert sess.demo.recorder.drain()  # the reader keeps up with you, as it does with a person's typing


def show_navigation(sess, probe):
    show(sess, key("l", "l", CMD))
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    show(sess, *typed("humanbenchmark.com/tests/reactiontime"), key("return", "\r"))
    probe.focus = (BODY, CHROME)
    sess.tick(0)
    chrome(probe, "humanbenchmark.com/tests/reactiontime", [el("AXStaticText", "Reaction Time Test", x=0, y=500)])
    sess.clock.sleep(1.0)
    sess.tick(0)


def test_with_no_task_it_watches_says_what_it_understood_and_keeps_lessons_and_a_macro(tmp_path):
    sess, brain, logs, probe, statuses, events = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    assert sess.demo.active and sess.control.observe is not None and not sess.task_active
    assert statuses[-1] == "observing" and [e["request"] for e in events if e.get("event") == "task_start"] == \
        ["watch me"]
    show_navigation(sess, probe)
    sess.submit_text("first the address bar")  # narration: not a task
    sess.tick(0)
    assert sess.demo.active and not sess.task_active and brain.calls == []
    sess.submit_text("done")
    run_until_idle(sess)
    assert not sess.demo.active and sess.control.observe is None and brain.calls == []
    assert any(line.startswith("💬 You pressed ⌘L") for line in logs)
    [lesson] = LessonStore(tmp_path).all()
    assert lesson.source == SHOWN and lesson.evidence[0]["events"][0] == "1. pressed 'cmd+L' in Google Chrome"
    [skill] = SkillStore(tmp_path).all()
    assert (skill.kind, skill.request, [s["action"]["kind"] for s in skill.steps]) == (
        "macro", "open the reaction time test", ["key", "type", "key"])
    assert [e for e in events if e.get("event") == "task_end"][-1]["success"]


def test_the_read_back_call_is_tagged_read_back_for_the_panel(tmp_path):
    """The wording of what you showed is its own model call (role "read-back"), shown as that, not as one of the
    Planner's; a "watch me" with no task running is a task of its own in the event stream, with its own card."""
    from wingman.live.face import Face

    sess, brain, logs, probe, _, _ = watched(tmp_path)
    face, seen = Face(), []
    sess.events.sink = lambda e: (seen.append(e), face.apply(e))
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("done")
    run_until_idle(sess)
    first = next(e for e in seen if e.kind == "call")
    assert first.role == "read-back"
    assert [e.kind for e in seen].count("task_start") == 1 and [e.kind for e in seen].count("task_end") == 1
    assert face.card.title == "Watch me" and face.card.log_path and face.card.ending.outcome == "done"
    boxes = [r for r in face.rows if r.kind == "call"]
    assert boxes[0].role == "Read-back"
    assert boxes[0].conclusion == ""  # its words are what Wingman said, shown once: in the ending
    assert all(b.role == "Planner Model (Slow), second look" for b in boxes[1:])  # naming the skill it saves (on the learner's
    # thread: before or after the end), the Planner's job
    assert face.card.ending.result.startswith("You pressed ⌘L")
    assert not any(r.kind == "said" and r.text == face.card.ending.result for r in face.rows)  # said once


def test_mid_task_it_stops_acting_while_it_watches_and_carries_on_with_your_steps_in_its_prompt(tmp_path):
    sess, brain, logs, probe, statuses, _ = watched(tmp_path, passes=[
        [{"action": "click", "element": 1}], [{"action": "wait", "seconds": 1}],
        [{"action": "done", "summary": "the reaction test is open"}]])
    sess.skills.verifier = None
    sess.submit_text("open the reaction time test")
    sess.tick(0)
    calls = len(brain.calls)
    sess.submit_text("let me show you")
    for _ in range(6):
        sess.tick(0)
    assert sess.demo.active and sess.task_active and len(brain.calls) == calls
    show_navigation(sess, probe)
    sess.resume()
    sess.tick(0)
    assert not sess.demo.active and sess.skills.task.unclean == "you showed it how midway"
    run_until_idle(sess)
    prompt = brain.calls[calls]["prompt"]
    assert "THE USER JUST SHOWED YOU HOW" in prompt and "Rule: In Google Chrome, go to" in prompt


def test_esc_esc_through_the_input_watcher_ends_it_keeps_it_and_neither_esc_is_a_step(tmp_path):
    sess, brain, logs, probe, _, events = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    show(sess, key("l", "l", CMD), *typed("humanbenchmark.com/tests/reactiontime"))
    for _ in range(2):
        sess.control.key_event(ESC_KEYCODE, False, "\x1b", 0, False)
    assert sess.demo.recorder.drain() and sess.control.killed.is_set()
    run_until_idle(sess)
    end = next(e for e in events if e.get("event") == "demonstration" and e["stage"] == "end")
    assert [s["kind"] for s in end["steps"]] == ["key", "type"] and not end["steps"][1].get("withheld")
    assert len(LessonStore(tmp_path).all()) == 1


def test_the_stop_button_while_watching_throws_it_away(tmp_path):
    sess, brain, logs, probe, _, events = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.stop_task()
    sess.tick(0)
    assert not sess.demo.active and "👀 Stopped watching (you pressed Stop); nothing kept." in logs
    assert LessonStore(tmp_path).all() == [] and SkillStore(tmp_path).all() == []


def test_cancel_mid_task_throws_it_away_and_the_task_carries_on_and_stop_ends_it(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path, passes=[[{"action": "click", "element": 1}]] * 3)
    sess.submit_text("open the reaction time test")
    sess.tick(0)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("never mind")
    sess.tick(0)
    assert not sess.demo.active and sess.task_active and LessonStore(tmp_path).all() == []
    sess.submit_text("watch me")
    sess.tick(0)
    sess.submit_text("stop")
    sess.tick(0)
    assert not sess.demo.active and not sess.task_active


@pytest.mark.parametrize("ending", ["done", "never mind", "broke"])
def test_a_task_resuming_after_watching_forgets_its_last_click_and_publishes_its_target_again(tmp_path, ending):
    """You may have navigated while it watched: the runner must not take that for its last click's doing and press
    Back on the page you went to (runner.notice), however watching ended."""
    from wingman.live import events as ev

    sess, brain, logs, probe, _, _ = watched(tmp_path, passes=[[{"action": "click", "element": 1}]] * 3)
    published = []
    sess.events.sink = published.append
    sess.submit_text("open the reaction time test")
    sess.tick(0)
    sess.submit_text("watch me")
    sess.tick(0)
    sess.runner._clicked = (CHROME, "example.com", "Search")  # its last click, remembered for the next read
    show_navigation(sess, probe)
    if ending == "broke":
        def fails():
            raise RuntimeError("the reader fell over")
        sess.demo.recorder.pump = fails
    else:
        sess.submit_text(ending)
    sess.tick(0)
    assert not sess.demo.active and sess.task_active
    assert sess.runner._clicked is None
    assert [t.why for t in published if isinstance(t, ev.Target)][-1] == "you showed me how"


def test_nothing_from_you_for_five_minutes_ends_it_and_keeps_what_was_shown(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.submit_text("let me show you")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.clock.sleep(demo.IDLE_END_S)
    run_until_idle(sess)
    assert any("nothing happened for 5 minutes" in line for line in logs) and len(LessonStore(tmp_path).all()) == 1


def test_done_with_nothing_shown_keeps_nothing_and_asks_no_model(tmp_path):
    model = FakeModel(reply_for())
    sess, brain, logs, probe, _, _ = watched(tmp_path, deliberate=model)
    sess.submit_text("watch me")
    sess.tick(0)
    sess.submit_text("that's it")
    run_until_idle(sess)
    assert "👀 Stopped watching: I didn't see you do anything, so nothing is kept." in logs and model.prompts == []


def test_with_learning_off_it_says_what_it_understood_and_keeps_nothing(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path, learn=False)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("your turn")
    run_until_idle(sess)
    assert "   (nothing kept: learning is off)" in logs and LessonStore(tmp_path).all() == []


def test_a_correction_right_after_is_kept_and_anything_else_runs_as_a_request(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("done")
    run_until_idle(sess)
    sess.submit_text("no, use the search box instead")
    run_until_idle(sess)
    assert not sess.task_active and [l.text for l in LessonStore(tmp_path).all() if l.source == TOLD] == [
        "In Google Chrome, use the search box instead"]
    sess.submit_text("Actually, open my calendar")
    sess.tick(0)
    assert sess.task_active


def test_the_read_back_names_why_no_skill_was_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "MAX_STEPS", 3)
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    show(sess, click(10, 105), click(10, 105), click(10, 405), click(250, 410))
    sess.submit_text("done")
    run_until_idle(sess)
    assert any("I kept only your first 3 steps, so I saved no skill" in line for line in logs)
    sess.submit_text("watch me")
    sess.tick(0)
    show(sess, click(10, 105))
    sess.demo.recorder.overflow = 2
    sess.submit_text("done")
    run_until_idle(sess)
    assert any("came too fast for me to keep" in line for line in logs)


TYPED_IN_SESSION = ["Иван Петров секрет", "王小明的秘密计划书", "🔥🚀💡 launch codes 🔥", "qZx" * 133, KIM]


@pytest.mark.fuzz
@pytest.mark.parametrize("text", TYPED_IN_SESSION)
def test_in_a_session_nothing_typed_and_echoed_reaches_any_file_the_log_or_the_model(tmp_path, text):
    """The acceptance test at session level: typed, echoed after entry in a text, a title and a clicked button."""
    def run(home, typed_text):
        model = FakeModel(reply_for(lessons=["In Google Chrome, type into 'Email' and press 'Return'"],
                                    readback="You typed into 'Email' and pressed 'Return'."))
        sess, brain, logs, probe, _, _ = watched(home, deliberate=model)
        sess.submit_text("watch me")
        sess.tick(0)
        probe.focus = (probe.screens[CHROME].elements[2], CHROME)
        show(sess, *typed(typed_text), key("return", "\r"))
        sess.tick(0)
        chrome(probe, title=f"{typed_text[:20]} - Docs", extra=[el("AXStaticText", typed_text, x=500, y=700),
                                                                el("AXButton", typed_text[:30], x=500, y=760)])
        sess.clock.sleep(1.0)
        sess.tick(0)
        show(sess, click(510, 765))
        sess.submit_text("done")
        run_until_idle(sess)
        files = "".join(p.read_text(errors="ignore") for p in home.rglob("*") if p.is_file())
        return "\n".join(logs) + json.dumps(model.prompts, ensure_ascii=False) + files

    out = run(tmp_path / "a", text)
    base = run(tmp_path / "b", "zzzz")
    for i in range(len(text) - 2):
        piece = text[i:i + 3]
        if piece.strip() and piece not in base:
            assert piece not in out, piece


def test_watch_me_and_done_said_aloud_start_and_end_it_through_speech_to_text(tmp_path):
    import numpy as np

    class Ears:
        def __init__(self, *texts):
            self.texts, self.heard = list(texts), []

        def transcribe(self, audio):
            self.heard.append(len(audio))
            return self.texts.pop(0)

    sess, brain, logs = live_session(tmp_path, [], FakeApp(name="Google Chrome", pid=CHROME))
    sess.ears = Ears("Watch me.", "Done.")
    probe = FakeProbe()
    chrome(probe)
    sess.demo.probe = probe
    sess.on_speech_end(np.zeros(16000, dtype=np.float32))
    sess.tick(0)
    assert sess.demo.active and sess.ears.heard == [16000] and brain.calls == []
    sess.on_speech_end(np.zeros(16000, dtype=np.float32))
    sess.tick(0)
    assert not sess.demo.active and brain.calls == []


# ---------------------------------------------------------------------------------------------- phase 0b: ordering


OTHER = 77


def other_app(probe, elements, app="Notes"):
    probe.window(OTHER, app, app, list(elements))


def test_a_first_read_of_an_app_made_after_typing_was_fed_adds_nothing():
    """A1: a click into an app never read yet, typing fed before the session thread makes any step; by the time the
    app is read (for that click's step) it shows what was typed."""
    rec, probe, clock = recorder()
    other_app(probe, [el("AXTextField", "Search", x=0, y=0), el("AXButton", "New Note", x=0, y=100)])
    probe.front, probe.focus = OTHER, (BODY, OTHER)
    rec.feed(click(10, 5))
    probe.focus = (probe.screens[OTHER].elements[0], OTHER)
    for e in typed("Project Falcon"):
        rec.feed(e)
    other_app(probe, [el("AXTextField", "Search", x=0, y=0), el("AXButton", "New Note", x=0, y=100),
                      el("AXButton", "Create note “Project Falcon”", x=0, y=200)])
    rec.pump()
    feed(rec, click(10, 205))
    settle(rec, clock)
    steps = rec.finish()
    assert not [l for l in rec.clean_labels if "Falcon" in l] and "Falcon" not in everything(steps)


def test_typing_into_an_app_never_read_adds_nothing_from_its_first_read():
    """A2: typed straight into an app not read yet (cmd+tab, then keys)."""
    rec, probe, clock = recorder()
    other_app(probe, [el("AXTextField", "To", x=0, y=0)])
    probe.front, probe.focus = OTHER, (probe.screens[OTHER].elements[0], OTHER)
    for e in typed(JANE):
        rec.feed(e)
    other_app(probe, [el("AXTextField", "To", x=0, y=0), el("AXButton", JANE, x=0, y=50)])
    rec.pump()
    feed(rec, key("tab", "\t"), click(10, 55))
    settle(rec, clock)
    steps = rec.finish()
    assert "jane" not in everything(steps) and not [l for l in rec.clean_labels if "jane" in l]


def test_a_settle_while_the_reader_is_still_behind_typed_keys_adds_nothing():
    """Race 2: the reader is stuck on the first key, the session thread settles meanwhile, still CLEAN."""
    hold = threading.Event()

    class Slow(FakeProbe):
        def focused(self):
            if threading.current_thread().name == "wingman-demonstration" and not hold.is_set():
                hold.wait(5)
            return self.focus

    probe = Slow()
    chrome(probe)
    rec, _, clock = recorder(probe)
    rec.start()
    hold.set()
    rec.feed(click(10, 105))
    rec.drain()
    hold.clear()
    rec.pump()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    for e in [*typed("Project Falcon"), key("return", "\r")]:
        rec.feed(e)
    time.sleep(0.05)
    probe.focus = (BODY, CHROME)
    chrome(probe, "example.com/results", extra=[el("AXLink", "Project Falcon", x=0, y=700)])
    clock.now += 1.0
    rec.pump()  # settles with the keys still unread
    assert "Project Falcon" not in rec.clean_labels
    hold.set()
    rec.drain()
    rec.pump()
    feed(rec, click(10, 705))
    settle(rec, clock)
    assert "Falcon" not in everything(rec.finish())


def test_a_read_held_for_unmade_steps_is_dropped_once_an_entry_comes_before_it():
    rec, probe, _ = recorder()
    rec.feed(key("a", "a"))  # fed, not yet made a step
    chrome(probe, extra=[el("AXButton", "a typed thing", x=0, y=600)])
    rec.look(CHROME)
    assert "a typed thing" not in rec.clean_labels and rec._held == []  # the watcher already saw the entry


def test_a_password_manager_popup_over_an_autofocused_field_is_never_named():
    """B1: its own process, over a field the page focused; he clicks his identity; the page logs in."""
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    probe.window(88, "1Password", "", [el("AXButton", "Jane Doe  " + JANE, x=700, y=230)])
    probe.front = 88
    feed(rec, click(710, 235))
    probe.front, probe.focus = CHROME, (BODY, CHROME)
    chrome(probe, "example.com/welcome", extra=[el("AXLink", "Signed in as " + JANE, x=0, y=600)])
    settle(rec, clock)
    feed(rec, click(10, 605))
    settle(rec, clock)
    steps = rec.finish()
    assert not rec.clean and "jane" not in everything(steps).lower()


def test_browser_autofill_under_an_autofocused_field_is_never_named():
    """B2: the same process's own autofill list."""
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    chrome(probe, extra=[el("AXMenuItem", JANE, x=0, y=230)])
    rec.look(CHROME)
    feed(rec, click(10, 235))
    steps = rec.finish()
    assert not rec.clean and "jane" not in everything(steps)


def test_an_unreadable_click_then_keyless_entry_names_nothing_after():
    """B3: a click whose element cannot be read, then dictation (no key events), then a results page."""
    rec, probe, clock = recorder()
    feed(rec, click(900, 900))
    assert not rec.clean
    feed(rec, click(10, 405))
    chrome(probe, "example.com/results", extra=[el("AXLink", "Results for my passcode is 4821-7730", x=0, y=600)])
    settle(rec, clock)
    feed(rec, click(10, 605))
    settle(rec, clock)
    out = everything(rec.finish())
    assert "4821-77" not in out and "passcode" not in out


def test_a_page_on_screen_just_after_typing_adds_nothing_but_later_pages_do():
    """C1 and item 8: what he typed shortly before it began may still be on screen."""
    probe = FakeProbe()
    chrome(probe, extra=[el("AXLink", "Project Falcon", x=0, y=700)])
    clock = Clock()
    rec = Recorder(probe, clock, typed_before=True)
    rec.look(CHROME)
    probe.focus = (BODY, CHROME)
    feed(rec, key("down"))  # no entry: the next page is reached while CLEAN
    chrome(probe, "example.com/next", extra=[el("AXButton", "Continue", x=0, y=700)])
    settle(rec, clock)
    assert "Project Falcon" not in rec.clean_labels and "Continue" in rec.clean_labels
    rec2 = Recorder(probe, clock, typed_before=True)
    chrome(probe, extra=[el("AXLink", "Project Falcon", x=0, y=700)])
    rec2.look(CHROME)
    feed(rec2, click(10, 705))
    assert "Falcon" not in everything(rec2.finish())


def test_typing_read_late_is_still_one_step_for_the_field_with_no_count():
    """len_leak: a late reader used to make one step per key, telling the length."""
    for field_index, secure in ((2, False), (3, True)):
        rec, probe, _ = recorder()
        probe.focus = (probe.screens[CHROME].elements[field_index], CHROME)
        rec.start()
        probe.gate = threading.Event()
        keys = [{**e, "chars": "", "secure_input": True} if secure else e for e in typed("hunter2-secret")]
        for e in [*keys, key("return", "\r")]:
            rec.feed(e)
        probe.gate.set()
        rec.drain()
        steps = rec.finish()
        assert [s.kind for s in steps] == ["type", "key"] and "14" not in everything(steps)


def test_a_focus_move_mid_typing_hides_both_fields():
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *typed("abc"))
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, *typed("def"))
    assert [(s.kind, s.withheld) for s in rec.finish()] == [("type", True), ("type", True)]


@pytest.mark.parametrize("text", ["²" * 14, "١٢٣٤٥٦", "٣/٤/٢٠٢٦", "Ⅻ"])
def test_digits_that_are_not_ascii_are_classified_without_error(text):
    assert typed_kind(text) in ("a word", "some text")
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *typed(text), click(10, 105))
    assert rec.finish()[0].typed in ("a word", "some text")


def test_a_recorder_error_ends_watching_with_a_plain_line_and_never_the_session(tmp_path, monkeypatch):
    sess, brain, logs, probe, _, events = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)

    def boom(text):
        raise ValueError(f"cannot read {text!r}")
    monkeypatch.setattr(demo, "typed_kind", boom)
    show(sess, *typed("secretword"), click(10, 105))
    sess.tick(0)
    assert not sess.demo.active and sess.control.observe is None
    assert "👀 Stopped watching: something went wrong while reading what you did; nothing kept." in logs
    sess.submit_text("watch me")  # the session lives on
    sess.tick(0)
    show(sess, *typed("secretword"))
    sess.submit_text("done")
    run_until_idle(sess)
    files = "".join(p.read_text(errors="ignore") for p in tmp_path.rglob("*") if p.is_file())
    assert "secretword" not in "\n".join(logs) + files


def test_an_event_past_its_shared_deadline_is_unreadable(monkeypatch):
    rec, probe, _ = recorder()
    times = iter([0.0, 0.0, demo.EVENT_BUDGET_S + 0.1, demo.EVENT_BUDGET_S + 0.1, 9.0, 9.0])
    monkeypatch.setattr(demo.time, "monotonic", lambda: next(times, 9.0))
    feed(rec, click(250, 410))
    assert not rec.clean and rec.finish()[0].label == ""


def test_a_drag_is_only_a_drag_past_a_few_points_and_printable_keys_are_timed():
    c = Control(takeover_pauses=False)
    got = []
    c.observe = got.append
    c._down_at = (100.0, 100.0)
    c.observed_drag((101.0, 102.0), False)  # a click's jitter
    assert got == []
    c.observed_drag((110.0, 100.0), False)
    c.observed_drag((120.0, 100.0), False)  # once per drag
    assert [e["kind"] for e in got] == ["drag"]
    c.key_event(KEYCODES["l"], False, "l", CMD, False)
    assert c.last_typed is None  # a shortcut types nothing
    c.key_event(KEYCODES["return"], False, "\r", 0, False)
    assert c.last_typed is None
    c.key_event(KEYCODES["a"], False, "a", 0, False)
    assert c.last_typed is not None


def test_closing_headless_ends_a_running_demonstration(tmp_path):
    from fakes import FakeScreen, ScriptedBrain
    from wingman.config import Settings
    from wingman.live.headless import HeadlessAgent

    app = FakeApp(name="Google Chrome", pid=CHROME)
    a = HeadlessAgent(Settings(home=tmp_path), log=lambda line: None, brain=ScriptedBrain([]), observer=app,
                      executor=app, screen=FakeScreen(), control=Control(), clients=(None, None),
                      frontmost=lambda: ("Google Chrome", CHROME), poll=0.005)
    probe = FakeProbe()
    chrome(probe)
    a.session.demo.probe = probe
    a.session.demo.start("watch me")
    assert a.session.control.observe is not None
    a.close()
    assert not a.session.demo.active and a.session.control.observe is None


# ---------------------------------------------------------------------------------------------- adversarial property


class Jittery(FakeProbe):
    """Reads that take a random few milliseconds, as a busy app's do."""

    def __init__(self, rng):
        super().__init__()
        self.rng = rng

    def _pause(self):
        time.sleep(self.rng.choice([0, 0, 0.001, 0.003]))

    def element_at(self, x, y):
        self._pause()
        return super().element_at(x, y)

    def focused(self):
        self._pause()
        return super().focused()


def adversarial(seed: int, text: str) -> tuple[str, set]:
    """One random attack: typed (or dictated after an unreadable click, or filled from another process's popup over an
    autofocused field), echoed on the same page, a new page, another app or an app never read, appearing before or
    after the reader and the session thread have caught up; then the echoes are clicked."""
    rng = random.Random(seed)
    probe = Jittery(rng)
    chrome(probe)
    clock = Clock()
    if rng.random() < 0.3:
        probe.focus = (probe.screens[CHROME].elements[2], CHROME)  # the page focused Email itself
    rec = Recorder(probe, clock)
    rec.look(CHROME)
    rec.start()
    session_behind, reader_waits = rng.random() < 0.5, rng.random() < 0.5
    attack = rng.choice(["type", "keyless", "popup"])
    if attack == "type":
        probe.focus = (probe.screens[CHROME].elements[2], CHROME)
        events = [click(10, 205), *typed(text), key("return", "\r")]
    elif attack == "keyless":
        events = [click(900, 900)]  # nothing under it: dictation follows, with no key events
    else:
        probe.window(88, "1Password", "", [el("AXButton", text[:60], x=700, y=230)])
        probe.front = 88
        events = [click(710, 235)]
    for e in events:
        rec.feed(e)
        if not reader_waits:
            rec.drain()
        if not session_behind:
            rec.pump()
    probe.front, probe.focus = CHROME, (BODY, CHROME)
    echoes = [el(rng.choice(["AXStaticText", "AXLink", "AXButton", "AXRow", "AXMenuItem", "AXHeading"]), v[:80],
                 x=500, y=600 + 30 * i)
              for i, v in enumerate([text, text[::-1], text.upper(), "Results for " + text, text[: len(text) // 2]])
              if v.strip()]
    placement = rng.choice(["same", "newpage", "other", "unread"])
    if placement in ("other", "unread"):
        probe.window(OTHER, "Messages", text[:30], echoes)
        probe.front = OTHER
        if placement == "other":
            rec.look(OTHER)
    else:
        chrome(probe, "example.com/start" if placement == "same" else "example.com/results", echoes, title=text[:40])
    if rng.random() < 0.5:
        rec.look(probe.front)  # a read started before the events above were made steps
    rec.drain()
    clock.now += 1
    rec.pump()
    for echo in echoes[:4]:
        rec.feed(click(echo.x + 5, echo.y + 5))
        if rng.random() < 0.5:
            rec.drain()
            clock.now += 1
            rec.pump()
    rec.drain()
    steps = rec.finish()
    return everything(steps) + json.dumps(sorted(rec.clean_labels), ensure_ascii=False), rec.clean_labels


@pytest.mark.fuzz
@pytest.mark.parametrize("seed", range(40))
def test_adversarial_property_nothing_typed_or_filled_comes_out(seed):
    rng = random.Random(10_000 + seed)
    alphabet = ALPHABETS[list(ALPHABETS)[seed % len(ALPHABETS)]]
    text = "".join(rng.choice(alphabet) for _ in range(rng.choice([3, 8, 40, 120, 400]))).strip() or alphabet[0] * 3
    out, clean = adversarial(seed, text)
    exempt = set().union(*(grams(label) for label in clean)) if clean else set()
    vocabulary = grams(adversarial(seed, "zzzz")[0])
    leaked = {g for g in grams(text) if g.strip() and g in out and g not in exempt | vocabulary}
    assert not leaked, sorted(leaked)[:5]


@pytest.mark.fuzz
@pytest.mark.parametrize("seed", range(8))
def test_adversarial_property_at_session_level_reaches_no_file_log_or_prompt(tmp_path, seed):
    rng = random.Random(20_000 + seed)
    alphabet = ALPHABETS[list(ALPHABETS)[seed % len(ALPHABETS)]]
    text = "".join(rng.choice(alphabet) for _ in range(rng.choice([4, 30, 200]))).strip() or alphabet[0] * 3

    def run(home, typed_text):
        model = FakeModel(reply_for(lessons=["In Google Chrome, type into 'Email' and press 'Return'"],
                                    readback="You typed into 'Email' and pressed 'Return'."))
        sess, brain, logs, probe, _, events = watched(home, deliberate=model)
        if seed % 2:
            probe.focus = (probe.screens[CHROME].elements[2], CHROME)  # autofocused
        sess.submit_text("watch me")
        sess.tick(0)
        probe.focus = (probe.screens[CHROME].elements[2], CHROME)
        for e in [click(10, 205), *typed(typed_text), key("return", "\r")]:
            sess.control.observe(e)  # the session thread does not keep up: no tick until the end
        probe.focus = (BODY, CHROME)
        chrome(probe, "example.com/after", title=f"{typed_text[:25]} - Docs",
               extra=[el("AXLink", typed_text[:60], x=500, y=700), el("AXRow", typed_text[::-1][:60], x=500, y=740)])
        assert sess.demo.recorder.drain()
        sess.tick(0)
        sess.clock.sleep(1.0)
        sess.tick(0)
        show(sess, click(510, 705), click(510, 745))
        sess.submit_text("done")
        run_until_idle(sess)
        files = "".join(p.read_text(errors="ignore") for p in home.rglob("*") if p.is_file())
        return "\n".join(logs) + json.dumps(model.prompts, ensure_ascii=False) + files

    out, base = run(tmp_path / "a", text), run(tmp_path / "b", "zzzz")
    leaked = {g for g in grams(text) if g.strip() and g in out and g not in grams(base)}
    assert not leaked, sorted(leaked)[:5]


# ---------------------------------------------------------------------------------------------- phase 0c: reads in flight


class InFlight(FakeProbe):
    """A probe whose window read can be interrupted: a hook runs inside read(), title(), where() or focused(), or
    right after focused() (the gap before the read is closed), on the session's own thread, as if he acted while
    the read was walking."""

    def __init__(self):
        super().__init__()
        self.hooks: dict = {}

    def _hook(self, name):
        if threading.current_thread() is threading.main_thread() and name in self.hooks:
            self.hooks.pop(name)()

    def read(self, pid):
        self._hook("read")
        return super().read(pid)

    def title(self, pid):
        self._hook("title")
        return super().title(pid)

    def where(self, pid, near=None, budget=None):
        self._hook("where")
        return super().where(pid, near, budget)

    def focused(self, deadline=None):
        self._hook("focused")
        found = super().focused(deadline)
        self._hook("after")
        return found


ENTRIES = ("key", "tab", "click_field", "cmdv", "menu_paste", "fill", "drag", "secure", "undo", "redo", "arrow",
           "kl_diff", "kl_same", "kl_nocount", "kl_first")
POINTS = ("read", "title", "where", "focused", "after")
DOCUMENTED = {"kl_same", "kl_nocount", "kl_first"}  # keyless, with no field seen with the focus: README limits


def entry_events(kind: str, text: str) -> list[dict]:
    return {"key": typed(text), "tab": [key("tab", "\t")], "click_field": [click(10, 205)],
            "cmdv": [key("v", "v", CMD)], "menu_paste": [click(310, 805)],
            "fill": [{"kind": "key", "keycode": KEYCODES["\\"], "chars": "\\", "flags": CMD}],
            "drag": [{"kind": "drag", "x": 10, "y": 205}],
            "secure": [{**e, "chars": "", "secure_input": True} for e in typed(text[:8] or "x")],
            "undo": [key("z", "z", CMD)], "redo": [key("z", "Z", CMD | SHIFT)], "arrow": [key("down")]}.get(kind, [])


def in_flight(entry: str, point: str, text: str, new_page: bool, focus_stays: bool) -> str:
    """He clicks a clean button; while a later read of the window walks, he makes an entry (fed from another thread,
    as the input watcher would) and the screen shows what went in; then he clicks what it shows. kl_*: the entry is
    keyless (dictation, autofill), a field changed with no key: kl_diff in length, kl_same not, kl_nocount in an editor
    with no text role, kl_first during a page's first read."""
    probe = InFlight()
    paste = el("AXMenuItem", "Paste", x=300, y=800)
    editor = el("AXGroup", "Document content", x=0, y=1000, w=600, h=100, editable=True) \
        if entry == "kl_nocount" else None

    def page(url, extra=(), title="Start page"):
        chrome(probe, url, title=title, extra=[paste, *([editor] if editor else []), *extra])
        if entry == "kl_same":
            probe.screens[CHROME].elements[2].value = "q" * len(text)
    page("example.com/start")
    rec, _, clock = recorder(probe)
    rec.start()
    rec.feed(click(10, 105))
    rec.drain()
    rec.pump()
    url = "example.com/results" if (new_page and not entry.startswith("kl_")) or entry == "kl_first" \
        else "example.com/start"
    page(url)
    if entry in ("kl_diff", "kl_same", "kl_nocount"):
        rec.look(CHROME)  # the page before he acts: a keyless change is told against it
    echo = [el(role, v[:80], x=0, y=600 + 40 * i)
            for i, (role, v) in enumerate(zip(["AXLink", "AXButton", "AXHeading"], [text, "Results for " + text,
                                                                                   text[::-1]])) if v.strip()]

    def act():
        probe.focus = (editor or probe.screens[CHROME].elements[2], CHROME)
        feeder = threading.Thread(target=lambda: [rec.feed(e) for e in entry_events(entry, text)])
        feeder.start()
        feeder.join()
        page(url, title=f"{text[:30]} - Search", extra=echo)
        if entry in ("kl_diff", "kl_same", "kl_first"):
            probe.screens[CHROME].elements[2].value = text
        if not focus_stays:
            probe.focus = (BODY, CHROME)
    probe.hooks[point] = act
    clock.now += 1
    rec.pump()
    rec.look(CHROME)
    rec.drain()
    rec.pump()
    probe.focus = (BODY, CHROME)
    for e in echo:
        rec.feed(click(e.x + 5, e.y + 5))
        rec.drain()
        clock.now += 1
        rec.pump()
    return everything(rec.finish()) + json.dumps(sorted(rec.clean_labels), ensure_ascii=False)


UNSHARED_ASCII = "QXZJVWKqxzjvwk0189#%&^~"  # shares no 3-character piece with the record's own words
MATRIX_SEEDS = [(True, True, "QXZ"),  # (new page, the focus stays in the field, what he enters)
                (False, False, "".join(random.Random(1).choice(UNSHARED_ASCII) for _ in range(400))),
                (True, False, "𝟘𝟙𝟚𝟛𝟜𝟝𝟞𝟟𝟠")]


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("point", POINTS)
def test_an_entry_made_while_a_read_is_in_flight_never_lets_that_read_count(entry, point):
    """Every kind of entry, at every point of a read (start, middle, address, focus, after the focus), on a new page
    or the same one, the focus staying in the field or leaving it, with texts of 3 and 400 characters and outside the
    Basic Multilingual Plane. A keyless entry that leaves no field seen with the focus is a README limit, not asserted
    here (it is pinned by its own test below)."""
    for new_page, focus_stays, text in MATRIX_SEEDS:
        if entry in DOCUMENTED and not focus_stays:
            continue
        focus_stays = focus_stays or entry == "arrow"  # an arrow picks a suggestion only while the field has the focus
        out = in_flight(entry, point, text, new_page, focus_stays)
        base = in_flight(entry, point, "~" * len(text), new_page, focus_stays)
        leaked = {g for g in grams(text) if g.strip() and g in out and g not in grams(base)}
        assert not leaked, (new_page, focus_stays, sorted(leaked)[:5])


@pytest.mark.parametrize("entry", ("key", "paste", "click_field", "dictation"))
def test_an_entry_while_a_read_is_in_flight_reaches_no_file_log_or_prompt(tmp_path, entry):
    text = "QXZJ жЯ中文 🔥 VWKqx"

    def run(home, typed_text):
        model = FakeModel(reply_for(lessons=["In Google Chrome, click 'Sign in'"], readback="You clicked 'Sign in'."))
        sess, brain, logs, _, _, events = watched(home, deliberate=model)
        probe = InFlight()
        chrome(probe, "example.com/start")
        sess.demo.probe = probe
        sess.submit_text("watch me")
        sess.tick(0)
        show(sess, click(10, 105))
        sess.tick(0)
        echo = [el("AXLink", typed_text, x=0, y=700), el("AXButton", "Open " + typed_text, x=0, y=740)]

        def act():
            probe.focus = (probe.screens[CHROME].elements[2], CHROME)
            feeder = threading.Thread(target=lambda: [sess.control.observe(e) for e in entry_events(entry, typed_text)])
            feeder.start()
            feeder.join()
            chrome(probe, "example.com/start", title=f"{typed_text} - Search", extra=echo)
            if entry == "dictation":
                probe.screens[CHROME].elements[2].value = typed_text
        probe.hooks["title"] = act
        sess.clock.sleep(1.0)
        sess.tick(0)
        sess.demo.recorder.drain()
        sess.tick(0)
        probe.focus = (BODY, CHROME)
        show(sess, click(5, 705), click(5, 745))
        sess.clock.sleep(1.0)
        sess.tick(0)
        sess.submit_text("done")
        run_until_idle(sess)
        files = "".join(p.read_text(errors="ignore") for p in home.rglob("*") if p.is_file())
        return "\n".join(logs) + json.dumps(model.prompts, ensure_ascii=False) + json.dumps(events, default=str) + files

    out, base = run(tmp_path / "a", text), run(tmp_path / "b", "zz")
    assert not {g for g in grams(text) if g.strip() and g in out and g not in grams(base)}


def test_the_first_read_waits_for_what_he_does_during_it(tmp_path):
    """M1: the input watcher is installed before the first read, so keys typed during it are seen and keep it out."""
    sess, brain, logs, _, _, events = watched(tmp_path)
    probe = InFlight()
    chrome(probe, "example.com/search", title="Search")
    sess.demo.probe = probe
    seen = {}

    def during():
        seen["observing"] = sess.control.observe is not None
        probe.focus = (probe.screens[CHROME].elements[2], CHROME)
        for e in typed("Falcon layoffs"):
            sess.control.observe(e)
        chrome(probe, "example.com/search", title="Search", extra=[el("AXLink", "Falcon layoffs memo", x=0, y=700)])
    probe.hooks["read"] = during
    sess.submit_text("watch me")
    sess.tick(0)
    assert seen == {"observing": True}
    sess.demo.recorder.drain()
    sess.tick(0)
    probe.focus = (BODY, CHROME)
    show(sess, click(5, 705))
    sess.submit_text("done")
    run_until_idle(sess)
    files = "".join(p.read_text(errors="ignore") for p in tmp_path.rglob("*") if p.is_file())
    assert "Falcon" not in files + "\n".join(logs)


def test_dictation_into_a_field_before_a_click_is_an_entry():
    """M2: text dictated into the page's own field (no key events), then a click on to a results page."""
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    probe.screens[CHROME].elements[2].value = "my passcode 4821-7730"  # dictated: the field changed, no key seen
    feed(rec, click(10, 405))
    assert not rec.clean
    probe.focus = (BODY, CHROME)
    chrome(probe, "example.com/results", title="my passcode 4821-7730 - Search",
           extra=[el("AXLink", "Results for my passcode 4821-7730", x=0, y=600)])
    settle(rec, clock)
    feed(rec, click(10, 605))
    settle(rec, clock)
    out = everything(rec.finish())
    assert "4821-77" not in out and "passcode" not in out


def test_a_field_changed_between_two_reads_of_its_page_with_no_key_is_an_entry():
    rec, probe, clock = recorder()
    feed(rec, click(10, 105))
    probe.screens[CHROME].elements[2].value = "autofilled jane"
    chrome(probe, extra=[el("AXButton", "Continue as jane", x=0, y=600)])
    probe.screens[CHROME].elements[2].value = "autofilled jane"
    settle(rec, clock)
    assert not rec.clean and "Continue as jane" not in rec.clean_labels


@pytest.mark.parametrize("unread_in", ("first", "second", "both"))
def test_a_field_whose_value_could_not_be_read_counts_as_changed(unread_in):
    probe = FakeProbe()
    chrome(probe)
    probe.screens[CHROME].elements[2].unread = unread_in != "second"
    rec, probe, clock = recorder(probe)
    feed(rec, click(10, 105))
    chrome(probe, extra=[el("AXButton", "Continue as jane", x=0, y=600)])
    probe.screens[CHROME].elements[2].unread = unread_in != "first"
    settle(rec, clock)
    assert not rec.clean and "Continue as jane" not in rec.clean_labels


def test_a_click_into_an_editable_region_is_an_entry_even_with_a_focus_read_on_the_page():
    probe = FakeProbe()
    chrome(probe, extra=[el("AXGroup", "Document content", x=0, y=600, w=600, h=100, editable=True)])
    rec, probe, _ = recorder(probe)
    assert "Document content" in rec.clean_labels
    feed(rec, click(10, 650))
    assert not rec.clean


@pytest.mark.parametrize("keys",[[key("z", "z", CMD)], [key("z", "Z", CMD | SHIFT)], [key("down")], [key("up")]])
def test_undo_redo_and_arrows_in_a_field_are_entries(keys):
    """M3/M4: undo or redo may put back what was typed; an arrow in a field may pick one of its suggestions."""
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *keys)
    assert not rec.clean


def test_an_arrow_with_the_focus_on_the_page_is_not_an_entry():
    rec, probe, _ = recorder()
    feed(rec, key("down"))
    assert rec.clean


def test_an_unreadable_focus_counts_as_a_text_field():
    """M5: a focus read that returns nothing fails closed."""
    rec, probe, _ = recorder()
    probe.focus = (None, None)
    chrome(probe, extra=[el("AXMenuItem", JANE, x=0, y=230)])
    rec.look(CHROME)
    feed(rec, click(10, 235))
    assert not rec.clean and "jane" not in everything(rec.finish())


def test_a_password_manager_in_front_with_no_focus_is_never_named():
    """M6: its own app in front, no focused element at all."""
    rec, probe, _ = recorder()
    probe.window(88, "1Password", "", [el("AXButton", "Jane Doe  " + JANE, x=700, y=230)])
    probe.front, probe.focus = 88, (None, 88)
    feed(rec, click(710, 235))
    assert not rec.clean and "jane" not in everything(rec.finish()).lower()


def test_an_autofocused_page_is_after_entry_from_its_first_read():
    """M7 and item 1: a page that puts the focus in a field names nothing, its own controls included."""
    rec, probe, clock = recorder()
    chrome(probe, "accounts.example.com/signin", title="Sign in", extra=[
        el("AXButton", "Continue as Jane Doe", x=0, y=500), el("AXLink", JANE, x=0, y=530),
        el("AXLink", "recent: divorce lawyer near me", x=0, y=560), el("AXButton", "Visa •••• 4242", x=0, y=590),
        el("AXButton", "Forgot password?", x=0, y=680)])
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)  # autofocus
    rec2 = Recorder(probe, clock)
    rec2.look(CHROME)
    assert not rec2.clean and rec2.clean_labels == set()
    probe.focus = (BODY, CHROME)
    feed(rec2, click(5, 505))
    assert "Jane" not in everything(rec2.finish())


def test_titles_are_named_only_from_a_clean_read():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)  # a field focused: what appears now is not clean
    feed(rec, click(10, 105))
    chrome(probe, title="Draft for Jane Doe")
    settle(rec, clock)
    assert "Jane" not in everything(rec.finish())


@pytest.mark.parametrize("text", ["²" * 14, "１２３４５６", "٠١٢٣٤٥", "𝟏𝟐𝟑𝟒𝟓𝟔", "\x00" * 5, "a\x00b", "😀" * 3, "\ud83d",
                                  CARD_NBSP, "x" * 100000, "", "   ", "١٢/٣١/٢٠٢٥", "Ⅻ",
                                  "½", "1e5", PHONE_E164])
def test_any_text_is_classified_without_error(text):
    """item 5 (item58.py): classification never raises, whatever was typed."""
    assert typed_kind(text)


@pytest.mark.parametrize("text", ["\ud83d\ude00", "\x00\x00\x00", "\ud83d", "١٢٣٤٥٦", "x" * 5000])
def test_odd_keys_make_a_step_and_never_an_error(text):
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    logs = []
    rec.log = logs.append
    feed(rec, *[{"kind": "key", "keycode": 0, "chars": c, "flags": 0} for c in text], key("tab", "\t"))
    steps = rec.finish()
    assert logs == [] and text[:3] not in everything(steps).replace("Tab", "")


def test_after_typing_just_before_nothing_on_screen_at_the_start_counts_in_any_window():
    """item 8 (item58.py I8): typed in Messages just before; 'watch me' read Chrome first; then a click in Messages."""
    probe = FakeProbe()
    chrome(probe)
    clock = Clock()
    rec = Recorder(probe, clock, typed_before=True)
    rec.look(CHROME)
    probe.window(OTHER, "Messages", "Messages", [el("AXTextField", "iMessage", x=0, y=0),
                                                 el("AXButton", "Reply to my passcode is 4821-7730", x=0, y=140)])
    probe.front, probe.focus = OTHER, (BODY, OTHER)
    feed(rec, click(5, 145))
    settle(rec, clock)
    assert "4821-77" not in everything(rec.finish())


def test_a_read_in_flight_when_a_paste_menu_click_arrives_does_not_count():
    """The same rule for clicks: a read that ends after a click was fed waits for it, and a paste drops it."""
    probe = InFlight()
    chrome(probe, extra=[el("AXMenuItem", "Paste", x=300, y=600)])
    rec, _, clock = recorder(probe)
    rec.start()

    def act():
        rec.feed(click(310, 605))
        chrome(probe, extra=[el("AXMenuItem", "Paste", x=300, y=600), el("AXStaticText", "LEDGER ZX40TEST", x=0, y=700)])
    probe.hooks["title"] = act
    rec.look(CHROME)
    rec.drain()
    rec.pump()
    assert "LEDGER ZX40TEST" not in rec.clean_labels and rec.filled


# ---------------------------------------------------------------------------------------------- phase 0d: keyless input


SECRET_QUERY = "my secret query zq"


def test_k1_dictation_into_the_address_bar_then_return_names_nothing_of_the_results():
    rec, probe, clock = recorder()
    feed(rec, key("l", "l", CMD))
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    probe.screens[CHROME].elements[0].value = SECRET_QUERY  # dictated: no key seen
    feed(rec, key("return", "\r"))  # Return with the focus in a field: an entry
    probe.focus = (BODY, CHROME)
    chrome(probe, "google.com/search", title=f"{SECRET_QUERY} - Google Search",
           extra=[el("AXLink", f"{SECRET_QUERY} - Wikipedia", x=0, y=600)])
    settle(rec, clock)
    feed(rec, click(5, 605))
    settle(rec, clock)
    assert "secret query" not in everything(rec.finish())


def test_k2c_a_chat_composer_focused_at_the_start_names_nothing_sent_from_it():
    probe = FakeProbe()

    def chat(rows):
        probe.window(OTHER, "WhatsApp", "WhatsApp", [el("AXTextArea", "Type a message", x=300, y=700, w=400),
                                                     *[el("AXButton", r, x=0, y=100 + 40 * i, w=250)
                                                       for i, r in enumerate(rows)]])
    chat(["Bob: lunch?", "Jane: ok"])
    probe.front, probe.focus = OTHER, (probe.screens[OTHER].elements[0], OTHER)
    clock = Clock()
    rec = Recorder(probe, clock)
    rec.look(OTHER)
    assert not rec.clean  # the composer has the focus: after entry from the first read
    rec.feed(key("return", "\r"))
    rec.pump()
    chat(["Bob: lunch?", f"Jane: {SECRET_QUERY}"])
    probe.focus = (BODY, OTHER)
    feed(rec, click(5, 105))
    settle(rec, clock)
    feed(rec, click(5, 145))
    settle(rec, clock)
    assert "secret query" not in everything(rec.finish())


@pytest.mark.parametrize("sees_field", [True, False])
def test_k4_and_k6_an_autofocused_field_dictated_into_names_nothing_after(sees_field):
    """K4 (a tag input turns the text into a chip) and K6 (the form is replaced on the same address)."""
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    rec = Recorder(probe, clock)
    rec.look(CHROME)
    probe.screens[CHROME].elements[2].value = SECRET_QUERY
    if not sees_field:
        probe.focus = (BODY, CHROME)
    feed(rec, click(10, 405))
    probe.window(CHROME, "Google Chrome", "Start page", [
        el("AXTextField", "Address and search bar", "example.com/start", 0, 0, 600, 30),
        el("AXHeading", f"Welcome, {SECRET_QUERY}", x=0, y=200), el("AXButton", f"Remove {SECRET_QUERY}", x=0, y=260)])
    probe.focus = (BODY, CHROME)
    settle(rec, clock)
    feed(rec, click(5, 265))
    settle(rec, clock)
    assert "secret query" not in everything(rec.finish())


def test_k7_dictation_then_a_scroll_that_moves_the_field_names_nothing():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    rec = Recorder(probe, clock)
    rec.look(CHROME)
    probe.screens[CHROME].elements[2].value = SECRET_QUERY
    feed(rec, {"kind": "scroll", "x": 10, "y": 10, "dy": -3})
    probe.focus = (BODY, CHROME)
    probe.window(CHROME, "Google Chrome", "Start page", [
        el("AXTextField", "Address and search bar", "example.com/start", 0, 0, 600, 30),
        el("AXTextField", "Email", SECRET_QUERY, x=0, y=100), el("AXButton", f"Search for {SECRET_QUERY}", x=0, y=500)])
    settle(rec, clock)
    feed(rec, click(5, 505))
    settle(rec, clock)
    assert "secret query" not in everything(rec.finish())


def test_an_editor_with_no_text_role_but_settable_is_a_field():
    """Item 4: contenteditable exposed as a group, a canvas editor (perception: value settable or an editable
    ancestor)."""
    rec, probe, clock = recorder()
    editor = el("AXGroup", "Document content", x=0, y=200, w=600, h=300, editable=True)
    chrome(probe, extra=[editor])
    probe.focus = (editor, CHROME)
    rec2 = Recorder(probe, clock)
    rec2.look(CHROME)
    assert not rec2.clean


# Documented behaviour (README "Not guaranteed"): pinned, so changing it is a decision.

def test_documented_a_same_length_keyless_replacement_with_no_field_focus_seen_can_be_named():
    rec, probe, clock = recorder()
    probe.screens[CHROME].elements[2].value = "a" * len(SECRET_QUERY)
    rec2 = Recorder(probe, clock)
    rec2.look(CHROME)
    probe.screens[CHROME].elements[2].value = SECRET_QUERY  # autofill, same length, the focus never seen there
    feed(rec2, click(10, 105))
    chrome(probe, extra=[el("AXButton", f"Did you mean {SECRET_QUERY}", x=0, y=600)])
    probe.screens[CHROME].elements[2].value = SECRET_QUERY
    settle(rec2, clock)
    assert f"Did you mean {SECRET_QUERY}" in rec2.clean_labels


def test_documented_text_in_an_editor_not_seen_as_a_field_with_the_focus_elsewhere_can_be_named():
    rec, probe, clock = recorder()
    editor = el("AXGroup", "Document content", x=0, y=200, w=600, h=300)  # no text role, nothing settable seen
    chrome(probe, extra=[editor])
    rec.look(CHROME)
    feed(rec, click(10, 105))
    chrome(probe, extra=[editor, el("AXLink", f"Share '{SECRET_QUERY}'", x=0, y=560)])
    settle(rec, clock)
    assert f"Share '{SECRET_QUERY}'" in rec.clean_labels


def test_documented_text_in_a_pages_first_read_can_be_named():
    rec, probe, clock = recorder()
    feed(rec, click(10, 105))
    chrome(probe, "example.com/next", extra=[el("AXLink", f"Results for {SECRET_QUERY}", x=0, y=600)])
    settle(rec, clock)
    assert f"Results for {SECRET_QUERY}" in rec.clean_labels


# The input watcher's own limits.

def test_a_listen_only_tap_starts_after_entry_and_says_so(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.control.listen_only = True
    sess.submit_text("watch me")
    sess.tick(0)
    assert not sess.demo.recorder.clean and sess.demo.recorder.clean_labels == set()
    assert "   (macOS only lets me listen to your input here, so I won't name anything on the screen.)" in logs


def test_with_input_monitoring_off_watching_starts_and_says_it_records_nothing(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.control.tap_ok = False
    sess.submit_text("watch me")
    sess.tick(0)
    assert sess.demo.active
    assert "   (Input Monitoring is off, so I can't see your clicks or keys: nothing you do will be recorded.)" in logs


def test_a_moment_the_tap_was_switched_off_is_an_entry():
    c = Control(takeover_pauses=False)
    rec, probe, _ = recorder()
    c.observe = rec.feed
    c.tap_lost()
    rec.pump()
    assert not rec.clean


def test_the_dictation_key_is_an_entry_and_makes_no_macro():
    rec, probe, _ = recorder()
    feed(rec, {"kind": "dictation"})
    assert not rec.clean and rec.filled


def test_secure_input_is_asked_at_each_event_since_its_keys_never_arrive():
    on = {"secure": False}
    rec = Recorder(FakeProbe(), Clock(), secure=lambda: on["secure"])
    chrome(rec.probe)
    rec.look(CHROME)
    on["secure"] = True
    feed(rec, click(10, 105))
    assert not rec.clean


def test_a_reader_that_cannot_keep_up_is_an_entry(monkeypatch):
    monkeypatch.setattr(demo, "RAW_CAP", 1)
    rec, probe, _ = recorder()
    rec.feed(click(10, 105))
    rec.feed(click(10, 105))  # past the cap: not kept, and what it was is not known
    rec.pump()
    assert rec.overflow == 1 and not rec.clean


def test_a_field_count_that_cannot_be_read_counts_as_changed():
    rec, probe, _ = recorder()
    probe.content = lambda e, deadline=None: None
    rec._field_prints[rec._field_key(probe.screens[CHROME].elements[2])] = 0
    assert rec._content_changed((rec._field_key(probe.screens[CHROME].elements[2]), None))


def test_counts_are_in_the_units_accessibility_uses():
    assert demo.utf16_len("😀a") == 3 and demo.utf16_len("ab") == 2


def test_nothing_with_a_fields_value_outlives_a_read():
    probe = FakeProbe()
    chrome(probe, extra=[el("AXTextField", "Note", "private words", x=0, y=600)])
    hidden_field = el("AXTextField", "Bookmarks search", "hidden words")
    probe.screens[CHROME].hidden.append(hidden_field)
    rec = Recorder(probe, Clock())
    view = rec.look(CHROME)
    assert view.obs.hidden == [] and probe.screens[CHROME].hidden == []
    assert all(e.value == "" for e in view.obs.elements if demo.is_field(e))


def test_typing_watch_me_in_wingmans_own_panel_does_not_count_as_typing_before(tmp_path):
    c = Control(takeover_pauses=False)
    c.ui_owns = lambda pos=None: True
    for ch in "watch me":
        c.key_event(KEYCODES.get(ch, KEYCODES["space"]), False, ch, 0, False)
    assert c.last_typed is None

    def run(home, typed_start):
        sess, brain, logs, probe, _, _ = watched(home)
        if typed_start:
            sess.control.ui_owns = lambda pos=None: True
            for ch in "watch me":
                sess.control.key_event(KEYCODES.get(ch, KEYCODES["space"]), False, ch, 0, False)
        sess.submit_text("watch me")
        sess.tick(0)
        show(sess, click(10, 105))
        sess.clock.sleep(1.0)
        sess.tick(0)
        show(sess, click(250, 410))
        sess.tick(0)
        return [s.phrase() for s in sess.demo.recorder.steps]

    assert run(tmp_path / "typed", True) == run(tmp_path / "said", False) == [
        "clicked Button 'Sign in'", "clicked Button 'Next'"]


@pytest.mark.parametrize("scenario", ["k1", "k6"])
def test_k1_and_k6_reach_no_file_log_or_prompt(tmp_path, scenario):
    text = "QXZJ жЯ中文 🔥 VWKqx"

    def run(home, t):
        model = FakeModel(reply_for(lessons=["In Google Chrome, press 'cmd+L'"], readback="You pressed cmd+L."))
        sess, brain, logs, probe, _, events = watched(home, deliberate=model)
        chrome(probe, "example.com/start")
        if scenario == "k6":
            probe.focus = (probe.screens[CHROME].elements[2], CHROME)
        sess.submit_text("watch me")
        sess.tick(0)
        if scenario == "k1":
            show(sess, key("l", "l", CMD))
            probe.focus = (probe.screens[CHROME].elements[0], CHROME)
            probe.screens[CHROME].elements[0].value = t
            show(sess, key("return", "\r"))
            probe.focus = (BODY, CHROME)
            chrome(probe, "google.com/search", title=f"{t} - Google Search",
                   extra=[el("AXLink", f"{t} - Wikipedia", x=0, y=600)])
        else:
            probe.screens[CHROME].elements[2].value = t
            probe.focus = (BODY, CHROME)
            show(sess, click(10, 405))
            probe.window(CHROME, "Google Chrome", "Start page", [
                el("AXTextField", "Address and search bar", "example.com/start", 0, 0, 600, 30),
                el("AXButton", f"Continue as {t}", x=0, y=600)])
        sess.tick(0)
        sess.clock.sleep(1.0)
        sess.tick(0)
        show(sess, click(5, 605))
        sess.clock.sleep(1.0)
        sess.tick(0)
        sess.submit_text("done")
        run_until_idle(sess)
        files = "".join(p.read_text(errors="ignore") for p in home.rglob("*") if p.is_file())
        return "\n".join(logs) + json.dumps(model.prompts, ensure_ascii=False) + json.dumps(events, default=str) + files

    out, base = run(tmp_path / "a", text), run(tmp_path / "b", "~~~~~~~~~~~~~~~~~")
    assert not {g for g in grams(text) if g.strip() and g in out and g not in grams(base)}


def test_a_watch_me_task_ends_with_its_hosted_spend(tmp_path):
    """Its read-back may use a hosted model: its TaskEnd carries the task's spend, as any task's end does."""
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    seen = []
    sess.events.sink = seen.append
    spent = {"cost": 0.02, "by": [{"role": "read-back", "model": "gpt-x", "cost": 0.02, "calls": 1,
                                   "estimated": False}], "day": 1.6}
    sess._task_spend_ended = lambda: spent
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("done")
    run_until_idle(sess)
    end = next(e for e in seen if e.kind == "task_end")
    assert (end.cost, end.spend, end.day_cost) == (0.02, tuple(spent["by"]), 1.6)
