"""A skill is for where it was learned: its app and site. It is offered, replayed and repaired only there; a task being
stepped hands a failed skill back to stepping instead of writing routines. The tic-tac-toe run of 2026-12-17 (a skill
learned on one site called on playtictactoe.org, then 285 s of repairs), replayed with fakes."""

import json
import time

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman import author
from wingman.perception import Element, Observation
from wingman.skills import Skill, SkillStore

LEARNED_WINDOW = "Play Tic-Tac-Toe against an AI - Google Chrome"
OTHER_WINDOW = "Tic-Tac-Toe - Play retro Tic-Tac-Toe online for free - Google Chrome"
CANNOT_READ = 'def run(w):\n    w.click(w.find(text="Start")[0])\n    w.fail("cannot read a 9-square board")\n'
NOT_YET = {"check": "the game is open", "complete": False}


class BrowserApp(FakeApp):
    """Chrome showing a page at `address`: the page's elements, then the address bar (the toolbar)."""

    address: str = ""

    def observe(self, vision, pid=None):
        obs = super().observe(vision, pid)
        bar = Element(len(obs.elements) + 1, "AXTextField", "Address and search bar", self.address, 0, 0, 600, 30)
        return Observation(self.name, obs.elements + [bar], pid=self.pid, content=len(obs.elements), page=True)


def browser(address: str) -> BrowserApp:
    app = BrowserApp(name="Google Chrome")
    app.address = address
    app.add("AXButton", "Start")
    app.add("AXStaticText", "PLAYER 0 TIE 0 COMPUTER 0")
    return app


def saved(tmp_path, **kw) -> Skill:
    fields = dict(name="play_tictactoe_until_win", kind="routine", app="Google Chrome",
                  request="play tic tac toe against the bot until you win",
                  description="Plays tic-tac-toe until it wins", code=CANNOT_READ)
    return SkillStore(tmp_path).save(Skill(**{**fields, **kw}))


def judge(done: bool = False):
    def reply(system, text):
        if system == author.VERIFY_SYSTEM:
            return json.dumps({"complete": done, "evidence": "won" if done else "",
                               "missing": "" if done else "no win"})
        return '{"lessons": []}'
    return FakeModel(reply, name="deliberate")


# ---------------------------------------------------------------- where a skill fits


def test_a_skill_fits_its_own_site_and_its_subdomains_only():
    s = Skill(name="s", kind="routine", app="Google Chrome", site="playtictactoe.org")
    assert s.fits("Google Chrome", "playtictactoe.org", True) and s.fits("Google Chrome", "m.playtictactoe.org", True)
    assert not s.fits("Google Chrome", "tictactoe.example.com", True)
    assert not s.fits("Google Chrome", "", True)  # a page whose site cannot be told is not its site
    assert not s.fits("Safari", "playtictactoe.org", True)


def test_a_skill_learned_with_no_site_fits_anywhere_in_its_app():
    s = Skill(name="s", kind="macro", app="Calculator", site="")
    assert s.fits("Calculator", "", False) and not s.fits("Notes", "", False)


def test_a_skill_that_opens_its_own_page_fits_anywhere():
    s = Skill(name="s", kind="macro", app="Google Chrome", site="example.com",
              steps=[{"action": {"kind": "open_url", "url": "example.com"}, "target": None}])
    assert s.fits("Notes", "", False) and s.fits("Google Chrome", "other.org", True)


def test_a_skill_from_before_sites_were_recorded_stays_off_pages_with_a_site_whatever_their_title():
    s = Skill(name="s", kind="routine", app="", window=LEARNED_WINDOW)  # the real file: no app, no site
    assert s.site is None
    assert not s.fits("Google Chrome", "playtictactoe.org", True)
    assert not s.fits("Google Chrome", "", True)  # a page whose address cannot be read: still a browser page
    assert s.fits("Google Chrome", "", False)  # not a page (the browser's own window): its app, as before
    assert Skill(name="t", kind="routine", app="Notes").fits("Notes", "", False)  # nothing recorded: its app


def test_only_skills_that_fit_here_are_offered(tmp_path):
    store = SkillStore(tmp_path)
    store.save(Skill(name="play_here", kind="routine", app="Google Chrome", site="playtictactoe.org",
                     request="play tic tac toe"))
    store.save(Skill(name="play_there", kind="routine", app="Google Chrome", site="tictactoe.example.com",
                     request="play tic tac toe and win"))
    names = [line.split("(")[0] for line in store.for_prompt("play tic tac toe", "Google Chrome",
                                                             here=("playtictactoe.org", True))]
    assert names == ["play_here"]


def test_a_successful_run_records_the_site_of_a_skill_from_before(tmp_path):
    saved(tmp_path, window=LEARNED_WINDOW)
    store = SkillStore(tmp_path)
    store.remember("play_tictactoe_until_win", window=LEARNED_WINDOW, site="tictactoe.example.com")
    assert store.get("play_tictactoe_until_win").site == "tictactoe.example.com"
    store.remember("play_tictactoe_until_win", site="elsewhere.org")  # what is recorded stays
    assert store.get("play_tictactoe_until_win").site == "tictactoe.example.com"


# ---------------------------------------------------------------- the run of 2026-12-17


def test_a_skill_learned_on_another_site_is_not_offered_and_not_run_when_called(tmp_path):
    app = browser("playtictactoe.org")
    saved(tmp_path, app="", window=LEARNED_WINDOW)  # as the real file: learned before sites were recorded
    coder = FakeModel([], name="coder")
    call = {"action": "skill", "name": "play_tictactoe_until_win", "args": {}}
    give_up = {"action": "done", "summary": "stopped", "success": False}
    sess, brain, logs = live_session(tmp_path, [[NOT_YET, call], [give_up]], app, coder=coder, deliberate=judge())
    sess.target_title = OTHER_WINDOW
    sess.submit_text("Can you try to navigate in Chrome a new tab to play tic-tac-toe against an easy bot?")
    run_until_idle(sess)
    assert "play_tictactoe_until_win" not in brain.calls[0]["prompt"]  # not offered
    assert app.log == []  # its program never ran: nothing was clicked
    assert "skill play_tictactoe_until_win -> not done here; do it step by step: it was learned on" \
        in brain.calls[1]["prompt"]
    assert any("not running play_tictactoe_until_win: it was learned on a site not known yet (it was learned before "
               "sites were recorded), and this is playtictactoe.org" in line for line in logs)
    assert any("🧰 skill play_tictactoe_until_win: not offered or run on web pages until its site is known" in line
               for line in logs)
    assert coder.prompts == []  # nothing repaired, nothing written
    skill = SkillStore(tmp_path).get("play_tictactoe_until_win")
    assert (skill.version, skill.runs, skill.fail_streak, skill.code) == (1, 0, 0, CANNOT_READ)


def test_a_skill_that_fails_on_its_own_site_in_a_stepped_task_goes_back_to_stepping(tmp_path):
    app = browser("playtictactoe.org")
    saved(tmp_path, site="playtictactoe.org")
    coder = FakeModel([], name="coder")
    call = {"action": "skill", "name": "play_tictactoe_until_win", "args": {}}
    give_up = {"action": "done", "summary": "stopped", "success": False}
    sess, brain, logs = live_session(tmp_path, [[NOT_YET, call], [give_up]], app, coder=coder, deliberate=judge())
    sess.submit_text("go to the tic tac toe game and beat the easy bot")
    run_until_idle(sess)
    assert "- play_tictactoe_until_win(): Plays tic-tac-toe until it wins" in brain.calls[0]["prompt"]
    assert app.log == [("click", "Start", None)]  # it ran, once
    assert coder.prompts == [] and any("not repairing play_tictactoe_until_win" in line for line in logs)
    assert len(brain.calls) == 2 and "ran skill play_tictactoe_until_win -> failed" in brain.calls[1]["prompt"]
    skill = SkillStore(tmp_path).get("play_tictactoe_until_win")
    assert (skill.version, skill.runs, skill.fail_streak) == (1, 1, 1)  # a real failure where it belongs: counted


def test_the_request_a_skill_was_learned_for_on_another_site_is_stepped_not_replayed(tmp_path):
    app = browser("playtictactoe.org")
    saved(tmp_path, site="tictactoe.example.com")
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "stopped", "success": False}]], app,
                                     coder=FakeModel([], name="coder"), deliberate=judge())
    sess.submit_text("play tic tac toe against the bot until you win")
    run_until_idle(sess)
    assert app.log == [] and len(brain.calls) == 1
    assert any("not replaying play_tictactoe_until_win: it was learned on tictactoe.example.com, and this is "
               "playtictactoe.org; working on it step by step" in line for line in logs)


def test_a_new_routine_is_saved_with_the_site_it_worked_on(tmp_path):
    app = browser("www.playtictactoe.org/easy")
    wins = 'def run(w):\n    w.click(w.find(text="Start")[0])\n    w.done("won")\n'
    coder = FakeModel([f"```python\n{wins}```"], name="coder")
    sess, brain, logs = live_session(tmp_path, [[NOT_YET, {"action": "automate", "goal": "play"}]], app,
                                     coder=coder, deliberate=judge(done=True))

    def triage(system, text):
        if system == author.TRIAGE_SYSTEM:
            return '{"kind": "routine", "reason": "asked for a script"}'
        return judge(done=True).replies(system, text)
    sess.skills.triager = FakeModel(triage, name="triage")
    sess.submit_text("write a script that plays tic tac toe here")
    run_until_idle(sess)
    [skill] = SkillStore(tmp_path).all()
    assert skill.kind == "routine" and skill.site == "playtictactoe.org"


# ---------------------------------------------------------------- skills from before sites were recorded


def test_titles_are_compared_as_the_page_names_itself():
    from wingman.skills import page_title

    assert page_title("(3) Inbox – Gmail - High memory usage - 512 MB - Google Chrome") == page_title("Inbox – Gmail")
    assert page_title(LEARNED_WINDOW) == page_title("Play Tic-Tac-Toe against an AI") == "play tic tac toe against an ai"


def prompt(tab: str, address: str) -> str:
    return (f'[12] TextField label="Address and search bar" value="{address}"\n'
            f'[14] RadioButton label="{tab}" checked\n[15] RadioButton label="Other tab" unchecked')


def write_run(runs, name, pairs):
    folder = runs / name
    folder.mkdir(parents=True)
    lines = [json.dumps({"event": "task_start", "request": "x"})]
    lines += [json.dumps({"event": "pass", "prompt": prompt(tab, address)}) for tab, address in pairs]
    (folder / "run.jsonl").write_text("\n".join(lines) + "\n")


def test_the_site_of_a_title_is_read_from_the_run_logs_only_when_it_is_clear(tmp_path):
    from wingman.skills import sites_by_title

    runs = tmp_path / "runs"
    write_run(runs, "a", [("Play Tic-Tac-Toe against an AI", "data.bangtech.com/algorithm/tic-tac-toe.htm")] * 4
              + [("Play Tic-Tac-Toe against an AI", "human benchmark test")])  # an address being typed
    write_run(runs, "b", [("New Tab", "google.com/search?q=x")] * 3  # a placeholder title has no site
              + [("Once", "once.org")]  # seen once: not enough
              + [("Mixed", "a.org"), ("Mixed", "b.org"), ("Mixed", "a.org")])  # two hosts: not clear
    assert sites_by_title(runs) == {"play tic tac toe against an ai": "data.bangtech.com"}


def test_skills_from_before_get_their_site_from_the_run_logs_when_the_session_starts(tmp_path):
    write_run(tmp_path / "runs", "a", [("Play Tic-Tac-Toe against an AI", "data.bangtech.com/x.htm")] * 2)
    saved(tmp_path, app="", window=LEARNED_WINDOW)
    SkillStore(tmp_path).save(Skill(name="unknown", kind="routine", window="Somewhere - Google Chrome"))
    before = (tmp_path / "skills" / "play_tictactoe_until_win.json").read_bytes()
    sess, brain, logs = live_session(tmp_path, [], browser("data.bangtech.com/x.htm"))  # the real start-up path
    store = SkillStore(tmp_path)
    assert store.get("play_tictactoe_until_win").site == "data.bangtech.com"
    assert store.get("unknown").site is None  # no evidence: left as it was
    assert "🧰 skill play_tictactoe_until_win: learned on data.bangtech.com (read from the run logs)" in logs
    backup = tmp_path / "skills" / f".backup-{time.strftime('%Y%m%d')}"
    assert (backup / "play_tictactoe_until_win.json").read_bytes() == before  # the file as it was, byte for byte
    assert (backup / "unknown.json").exists()  # every file it might change, copied before the first write


def test_run_logs_that_did_not_change_are_not_read_again_for_skills_still_unknown(tmp_path, monkeypatch):
    from wingman import skills

    write_run(tmp_path / "runs", "a", [("Elsewhere", "elsewhere.org")] * 2)
    store = SkillStore(tmp_path)
    store.save(Skill(name="unknown", kind="routine", window="Somewhere - Google Chrome"))
    reads = []
    real = skills.sites_by_title
    monkeypatch.setattr(skills, "sites_by_title", lambda runs: reads.append(runs) or real(runs))
    assert [s.name for s in store.backfill_sites(tmp_path / "runs")[1]] == ["unknown"]
    assert [s.name for s in store.backfill_sites(tmp_path / "runs")[1]] == ["unknown"] and len(reads) == 1
    write_run(tmp_path / "runs", "b", [("Somewhere", "somewhere.org")] * 2)  # a new run: read again, and found
    found, left = store.backfill_sites(tmp_path / "runs")
    assert len(reads) == 2 and [s.site for s in found] == ["somewhere.org"] and left == []
    assert not (tmp_path / "skills" / f".backup-{time.strftime('%Y%m%d')}" / "elsewhere.json").exists()


def test_when_the_window_cannot_be_read_a_skill_does_not_run(tmp_path):
    app = browser("playtictactoe.org")
    skill = saved(tmp_path, site="playtictactoe.org")
    sess, brain, logs = live_session(tmp_path, [], app)

    def unreadable(vision, pid=None):
        raise RuntimeError("AX error -25204")
    sess.observer.observe = unreadable
    assert sess.skills.run_skill(skill.name, {}) == 1 and app.log == []
    assert sess.recent[-1] == ("skill play_tictactoe_until_win -> not done here; do it step by step: the window could "
                               "not be read to tell where this is")


def test_a_skill_that_fails_in_a_stepped_task_that_got_done_anyway_is_not_repaired_in_the_background(tmp_path):
    app = browser("playtictactoe.org")
    saved(tmp_path, site="playtictactoe.org")
    coder = FakeModel([], name="coder")
    call = {"action": "skill", "name": "play_tictactoe_until_win", "args": {}}
    sess, brain, logs = live_session(tmp_path, [[NOT_YET, call]], app, coder=coder, deliberate=judge(done=True))
    sess.submit_text("go to the tic tac toe game and beat the easy bot")
    run_until_idle(sess)
    assert not sess.task_active and coder.prompts == []
    skill = SkillStore(tmp_path).get("play_tictactoe_until_win")
    assert (skill.version, skill.code) == (1, CANNOT_READ)
