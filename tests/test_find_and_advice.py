"""Reading a page: a `find` action answered from a read of the whole page (the usual read keeps the first 60 lines
of text), and more of the page's text for a question. Advice, "missing" and review texts that are not words (an id
picked out of a reply) are not shown. A scroll that moved nothing says what works and is not tried again as it was.
Fakes only."""

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman import author
from wingman.perception import Element, Observation

ID = "msg_bdrk2t3x7d6k4qrl6qy7464q3j665b7h6x6t6q6q6q6q6"


class LongPage(FakeApp):
    """An article: 400 lines of text, the launch date far down. observe() keeps the first 60 lines of text, as the
    real read does; read_all() reads them all."""

    def __init__(self, lines: int = 400):
        super().__init__(name="Google Chrome", pid=42)
        self.reads_all = 0
        for i in range(lines):
            self.add("AXStaticText", f"Paragraph {i} of the Hubble article.").interactive = False
        if lines > 301:
            self.elements[300].label = "Launch date"
            self.elements[301].label = "24 April 1990, 12:33:51 UTC"

    def observe(self, vision, pid=None, max_text=60):
        obs = super().observe(vision, pid)
        return Observation(obs.app, obs.elements[:max_text], pid=obs.pid)

    def read_all(self, pid, max_text=1000, budget_s=4.0):
        self.reads_all += 1
        return self.observe(False, pid, max_text=max_text)


QUESTION = "What is the launch date shown on this page?"


def test_find_answers_from_the_whole_page_with_the_neighbouring_text(tmp_path):
    page = LongPage()
    sess, brain, logs = live_session(tmp_path, [
        [{"check": "The launch date is not in the visible text.", "complete": False}, {"action": "find",
                                                                                         "text": "launch date"}],
        [{"action": "say", "text": "The launch date is 24 April 1990."}]], page)
    sess.submit_text(QUESTION)
    run_until_idle(sess)
    second = brain.calls[1]["prompt"]
    assert ('FOUND ON THE PAGE for "launch date":\n- StaticText "Launch date" | before: "Paragraph 299 of the Hubble '
            'article." | after: "24 April 1990, 12:33:51 UTC"') in second
    assert "FOUND ON THE PAGE" not in brain.calls[0]["prompt"]
    assert sess.skills.last_score["outcome"] == "answered"
    assert any(line == '🔍 find "launch date"' for line in logs)


def test_find_says_when_nothing_matches_and_is_shown_only_once(tmp_path):
    page = LongPage(lines=20)
    sess, brain, _ = live_session(tmp_path, [[{"action": "find", "text": "landing date"}],
                                             [{"check": "nothing", "complete": False}, {"action": "find",
                                                                                         "text": "Paragraph 3"}],
                                             [{"action": "done", "summary": "x", "success": False}]], page)
    sess.submit_text("find the landing date")
    run_until_idle(sess)
    assert 'FOUND ON THE PAGE for "landing date": nothing on the page contains it' in brain.calls[1]["prompt"]
    assert "landing date" not in brain.calls[2]["prompt"].split("FOUND ON THE PAGE")[-1]
    assert 'FOUND ON THE PAGE for "Paragraph 3":' in brain.calls[2]["prompt"]
    assert '{"action": "find", "text": "launch"}' in brain.calls[0]["system"]


def test_a_question_reads_and_shows_more_of_the_pages_text(tmp_path):
    for request, sees_line_90 in ((QUESTION, True), ("Open the launch section", False)):
        page = LongPage()
        sess, brain, _ = live_session(tmp_path, [[{"action": "done", "summary": "x", "success": False}]], page)
        sess.submit_text(request)
        run_until_idle(sess)
        assert ("Paragraph 90 of" in brain.calls[0]["prompt"]) is sees_line_90
        assert ("Paragraph 39 of" in brain.calls[0]["prompt"]) and ("Paragraph 45 of" in brain.calls[0]["prompt"]) \
            is sees_line_90  # the usual step prompt shows 40 lines of text


# ---------------------------------------------------------------- advice that is not words


def test_advice_that_is_an_id_is_no_advice_and_json_advice_is_found_by_its_key():
    advice = author.rethink(FakeModel([f'{{"id": "{ID}", "advice": "Scroll down to the infobox and read the '
                                       f'launch date."}}']), "q", "", [])
    assert advice == "Scroll down to the infobox and read the launch date."
    assert author.rethink(FakeModel([ID]), "q", "", []) == ""
    assert author.rethink(FakeModel([f'{{"id": "{ID}", "n": 3}}']), "q", "", []) == ""
    verdict = author.verify_completion(FakeModel([f'{{"complete": false, "missing": "{ID}"}}']), "q", "", [])
    assert verdict["missing"] == "no on-screen evidence that the request is complete"
    review = author.review_progress(FakeModel([f'{{"progressing": false, "why": "{ID}"}}']), "q", 60, [], "", "",
                                    "")
    assert review == {"progressing": False, "why": ""}
    assert author.plausible("The infobox is cut off at the bottom.") and not author.plausible("ok")


# ---------------------------------------------------------------- a scroll that moved nothing


def test_a_failed_scroll_says_what_works_and_is_not_tried_again_as_it_was(tmp_path):
    class NoScroll(FakeApp):
        def execute(self, action, point, pid=None, ref=None):
            if action.kind == "scroll":
                raise RuntimeError("could not scroll: ax_scroll_bar: no effect")
            return super().execute(action, point, pid, ref)

    app = NoScroll(name="Google Chrome", pid=42)
    app.elements.append(Element(0, "AXStaticText", "Hubble", "", 0, 0, 100, 20, interactive=False))
    sess, brain, _ = live_session(tmp_path, [[{"action": "scroll", "dy": -5}], [{"action": "scroll", "dy": -5}],
                                             [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("scroll down the article")
    run_until_idle(sess)
    assert ('scrolling down -> not done: scrolling did not move the page; use find, or page down with the key '
            '"pagedown"') in brain.calls[1]["prompt"].lower()
    assert ('scroll -> not done: that scroll already failed to move the page; use find, or page down with the key '
            '"pagedown"') in brain.calls[2]["prompt"]


def test_the_second_opinion_is_asked_for_plain_text_through_the_same_wrappers():
    """Its prompt asks for plain sentences, but the Careful brain's profile has JSON mode on (Ollama's "format":
    "json"), so the advice came back as an object and was often recorded as "". The call goes out with JSON mode
    off, through the same stop and call-record wrappers; the client itself keeps JSON mode for its other calls."""
    from wingman.live.engine import Metered

    class Judge(FakeModel):
        def complete(self, system, text, image_jpeg=None):
            self.modes.append(self.profile.json_mode)
            return super().complete(system, text, image_jpeg)

    class Calls:
        def __init__(self):
            self.roles = []

        def call_started(self, role, profile):
            self.roles.append((role, profile.json_mode))

        def call_ended(self, *a, **k):
            pass

    judge = Judge(["Press the Clear key first, then type the numbers.", '{"complete": true}'])
    judge.modes = []
    assert judge.profile.json_mode
    calls = Calls()
    client = author.Interruptible(Metered(judge, "careful", calls), lambda: (lambda: False))
    assert author.rethink(client, "work out 37 x 49", "", []) == "Press the Clear key first, then type the numbers."
    assert judge.modes == [False] and calls.roles == [("careful", False)]
    author.verify_completion(client, "q", "", [])  # another call on the same client: still JSON
    assert judge.modes == [False, True] and judge.profile.json_mode
