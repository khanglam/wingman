"""The two-speed coder: fast attempts, and one deep attempt after coder_deep_after failed fast ones in a row. A deep
reply cut off at its limit ends deep attempts for the task; the warmer same-program retry is only for a coder that
does not think; every attempt says which coder wrote it. Fakes only."""

from dataclasses import replace

from fakes import FakeApp, FakeModel, make_world
from wingman import author
from wingman.config import Settings
from wingman.develop import develop
from wingman.models import Usage
from wingman.practice import Trial, practice
from wingman.runs import write_attempts
from wingman.sims import SimClock
from wingman.skills import Skill, SkillStore


def failing(tag, n):
    return [f'```python\ndef run(w):\n    w.fail("{tag} {i}")\n```' for i in range(n)]


def thinking(model):
    model.profile = replace(model.profile, think="low")
    return model


def loop(coder, attempts, **kw):
    app = FakeApp(name="Counter")
    app.add("AXButton", "Add")
    clock = SimClock()
    return develop(coder, "count to 2", lambda memory: make_world(app, clock=clock, memory=memory), attempts, **kw)


def test_three_fast_attempts_then_one_deep_then_fast_again():
    fast, deep = FakeModel(failing("fast", 5), name="fast"), FakeModel(failing("deep", 1), name="deep")
    logs, records = [], []
    dev = loop(fast, 6, deep=deep, deep_after=3, log=logs.append, record=records.append)
    assert [a.coder for a in dev.attempts] == ["fast", "fast", "fast", "deep", "fast", "fast"]
    assert "🤖 writing a routine (deep) for: count to 2" in logs  # a fresh write, not a repair
    assert [(r["coder"], r["coder_model"]) for r in records][3] == ("deep", "deep")
    assert dev.fast_fails == 2 and not dev.deep_off  # carried to the next call in the same task
    first = loop(FakeModel(failing("x", 3), name="fast"), 1, deep=deep, deep_after=3, fast_fails=2)
    assert [a.coder for a in first.attempts] == ["fast"] and first.fast_fails == 3


def test_a_deep_attempt_cut_off_ends_deep_attempts_for_the_task():
    class Deep:
        profile = replace(FakeModel([]).profile, name="deep", think="low")
        last_usage = None

        def complete(self, system, text, image_jpeg=None):
            self.last_usage = Usage(output_tokens=12000, finish="length")
            return "```python\ndef run(w):\n    while True:\n        w.find("

    dev = loop(FakeModel(failing("fast", 8), name="fast"), 9, deep=Deep(), deep_after=3)
    assert [a.coder for a in dev.attempts] == ["fast"] * 3 + ["deep"] + ["fast"] * 5
    assert dev.attempts[3].problem.startswith("your reply was cut off") and dev.deep_off


def test_the_warmer_retry_is_only_for_a_coder_that_does_not_think():
    class Coder(FakeModel):
        def complete(self, system, text, image_jpeg=None, *, stable="", temperature=None):
            self.temperatures = getattr(self, "temperatures", []) + [temperature]
            return super().complete(system, text)

    same = failing("same", 1) * 3
    fast = Coder(same, name="fast")
    loop(fast, 2)
    assert fast.temperatures == [None, None, 0.7]  # asked once more, warmer
    slow = thinking(Coder(same, name="think"))
    deep = FakeModel(failing("deep", 1), name="deep")
    dev = loop(slow, 3, deep=deep, deep_after=3)
    assert slow.temperatures == [None, None]  # no warmer retry for a thinking coder
    assert [a.coder for a in dev.attempts] == ["fast", "fast", "deep"]  # the other coder tries next
    assert dev.attempts[1].problem == "the same program was returned again"


def test_the_attempt_file_names_the_coder(tmp_path):
    import json

    records = []
    loop(FakeModel(failing("fast", 1), name="qwen4-code"), 2, deep=FakeModel(failing("deep", 1), name="qwen4-think"),
         deep_after=1, record=records.append)
    (tmp_path / "run.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
    write_attempts(tmp_path)
    assert "# coder: fast (qwen4-code)" in (tmp_path / "routines" / "attempt-01.py").read_text()
    assert "# coder: deep (qwen4-think)" in (tmp_path / "routines" / "attempt-02.py").read_text()


def test_no_deep_coder_means_fast_only():
    dev = loop(FakeModel(failing("fast", 5), name="fast"), 5, deep_after=1)
    assert {a.coder for a in dev.attempts} == {"fast"}
    s = Settings()
    s.coder_deep_model = ""
    assert author.deep_coder_client(s, factory=lambda p: p) is None


def test_judgment_calls_cap_their_output_and_the_coders_keep_theirs(tmp_path):
    from wingman.config import load_settings

    (tmp_path / "c.toml").write_text("")
    s = load_settings(tmp_path / "c.toml")
    deliberate, coder = author.role_clients(s, log=lambda _: None, factory=lambda p: p)
    triage, verify = author.checker_clients(s, log=lambda _: None, factory=lambda p: p)
    deep = author.deep_coder_client(s, factory=lambda p: p)
    assert deliberate.max_tokens == s.deliberate_max_tokens == 4000 and verify.max_tokens == 4000
    assert triage.max_tokens <= s.triage_max_tokens
    assert (coder.name, coder.max_tokens) == ("qwen4-code", 4000) and (deep.name, deep.max_tokens) == ("qwen4-think",
                                                                                                       12000)
    assert author.thinks(FakeModel([])) is False and author.thinks(thinking(FakeModel([]))) is True


def test_practice_starts_with_a_deep_write_and_asks_the_deep_coder_again_after_three_unkept_rounds(tmp_path):
    store = SkillStore(tmp_path)
    store.save(Skill(name="play", kind="routine", request="play",
                     code='def run(w):\n    w.click(w.find(text="Start")[0])\n    w.done("v1")\n'))
    fast = FakeModel([f'CHANGE: fast {i}\n```python\ndef run(w):\n    w.done("fast {i}")\n```' for i in range(5)])
    deep = FakeModel(['```python\ndef run(w):\n    w.done("deep weak")\n```',
                      '```python\ndef run(w):\n    w.done("deep")\n```'], name="deep")
    lines = []

    def run(skill):
        score = 4 if "weak" in skill.code else 9 if "deep" in skill.code else 5
        return Trial(True, score, "points", "done", notes=["started the game"])

    result = practice(store, "play", run, fast, rounds=5, patience=10, confirm_runs=1, deep=deep, deep_after=3,
                      log=lines.append)
    assert [r.coder for r in result.rounds] == ["deep", "fast", "fast", "fast", "deep"]
    assert not result.rounds[0].kept and result.rounds[4].kept and '"deep"' in store.get("play").code
    system, text = deep.prompts[0]
    assert system == author.WRITE_SYSTEM and "already works and scores 5" in text  # a fresh write, short note
    assert 'The current program uses w.click, w.done, w.find; looks for "Start"; and noted: started the game' in text


# ---------------------------------------------------------------- the deep coder writes first, the fast one repairs


def test_the_deep_coder_writes_the_first_program_and_the_fast_one_repairs():
    fast, deep = FakeModel(failing("fast", 4), name="fast"), FakeModel(failing("deep", 2), name="deep")
    dev = loop(fast, 6, deep=deep, deep_after=3, coder_first="deep")
    assert [a.coder for a in dev.attempts] == ["deep", "fast", "fast", "fast", "deep", "fast"]
    assert deep.prompts[0][0] == author.WRITE_SYSTEM and all(s == author.REPAIR_SYSTEM for s, _ in fast.prompts[:3])
    again = deep.prompts[1][1]  # the second deep go: a fresh write with a short note, not the repair prompt
    assert "YOUR PROGRAM:" not in again and "ABOUT YOUR LAST REPLY: earlier programs for this failed: " in again
    note = again.split("ABOUT YOUR LAST REPLY: ")[1].split("\n\n")[0]
    assert len(note) < 600 and "attempt 4: your program gave up" in note


def test_a_deep_first_write_cut_off_hands_over_to_the_fast_coder():
    class Deep:
        profile = replace(FakeModel([]).profile, name="deep", think="low")
        last_usage = None

        def complete(self, system, text, image_jpeg=None):
            self.last_usage = Usage(output_tokens=12000, finish="length")
            return "```python\ndef run(w):\n    for i in range("

    fast = FakeModel(failing("fast", 5), name="fast")
    dev = loop(fast, 6, deep=Deep(), deep_after=3, coder_first="deep")
    assert [a.coder for a in dev.attempts] == ["deep"] + ["fast"] * 5 and dev.deep_off
    assert fast.prompts[0][0] == author.WRITE_SYSTEM  # nothing to repair yet: the fast coder writes


def test_coder_first_is_a_setting_and_the_doctor_names_the_roles(tmp_path):
    from wingman.config import load_settings

    (tmp_path / "c.toml").write_text('coder_first = "fast"\n')
    assert load_settings(tmp_path / "c.toml").coder_first == "fast"
    (tmp_path / "bad.toml").write_text('coder_first = "slow"\n')
    import pytest

    with pytest.raises(ValueError, match="coder_first must be deep or fast"):
        load_settings(tmp_path / "bad.toml")


def test_a_candidate_must_beat_the_current_average_by_half_the_current_versions_own_spread(tmp_path):
    from wingman.config import Settings

    store = SkillStore(tmp_path)
    store.save(Skill(name="catch", kind="routine", request="play catch", code='def run(w):\n    w.done("v1")\n'))
    v1_scores = iter([33, 39, 33, 39])
    fast = FakeModel(['CHANGE: a\n```python\ndef run(w):\n    w.done("a")\n```',
                      'CHANGE: b\n```python\ndef run(w):\n    w.done("b")\n```'])
    lines = []

    def run(skill):
        if '"v1"' in skill.code:
            return Trial(True, next(v1_scores), "caught", "done")
        return Trial(True, 38 if '"a"' in skill.code else 40, "caught", "done")

    result = practice(store, "catch", run, fast, rounds=2, patience=10, confirm_runs=2, log=lines.append)
    assert ("   v1 scored 33 and 39: differences under about 6 are within its own spread; a candidate must beat its "
            "average by more than 3") in lines
    assert not result.rounds[0].kept  # 38 against 36: inside the spread
    assert any("the candidate scored 38 is not above 36 + 3" in line for line in lines)
    assert result.rounds[1].kept  # 40 against 36 (v1's four runs): more than 3 above
    assert Settings().practice_confirm_runs == 2


def test_a_deep_first_candidate_cut_off_hands_the_round_to_the_fast_coder(tmp_path):
    class Deep:
        profile = replace(FakeModel([]).profile, name="deep", think="low")
        last_usage = None

        def complete(self, system, text, image_jpeg=None):
            self.last_usage = Usage(output_tokens=12000, finish="length")
            return "```python\ndef run(w):\n    while True:\n"

    store = SkillStore(tmp_path)
    store.save(Skill(name="play", kind="routine", request="play", code='def run(w):\n    w.done("v1")\n'))
    fast = FakeModel(['CHANGE: f\n```python\ndef run(w):\n    w.done("f")\n```'])
    lines = []
    result = practice(store, "play", lambda s: Trial(True, 5, "points", "done"), fast, rounds=1, confirm_runs=1,
                      deep=Deep(), log=lines.append)
    assert result.rounds[0].coder == "fast" and result.rounds[0].change == "f"
    assert any("cut off at its token limit: the fast coder proposes instead" in line for line in lines)
