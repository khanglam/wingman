import json
import shutil
import subprocess
import threading
import urllib.error
import urllib.request

import pytest

from wingman.bench import TASKS, TaskServer, compare, load_results, render_table, run_suite
from wingman.bench.harness import BenchResult, default_results_path
from wingman.bench.server import PAGES_DIR
from wingman.bench.tasks import (form_expected, form_validate, percentile, score_catch, score_form, score_reaction,
                                 score_tictactoe, score_whack)


@pytest.fixture
def server():
    with TaskServer() as s:
        yield s


def post(server, report):
    req = urllib.request.Request(f"{server.base_url}/report", json.dumps(report).encode(),
                                 {"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status


def get(url):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, resp.headers.get("Content-Type"), resp.read()


def rep(type_, wall=0.0, seq=0, **payload):
    return {"type": type_, "wall": wall, "seq": seq, "payload": payload}


# --- server ---

def test_server_serves_pages_and_round_trips_reports(server):
    status, ctype, body = get(server.url("tictactoe.html", run="r1", seed=3))
    assert status == 200 and ctype.startswith("text/html") and b"Wingman bench: Tic-tac-toe" in body
    assert get(f"{server.base_url}/bench.js")[1].startswith("text/javascript")
    assert post(server, {"run": "r1", "task": "tictactoe", "type": "ready", "seq": 0, "wall": 2, "payload": {}}) == 204
    assert post(server, {"run": "r1", "type": "move", "seq": 1, "wall": 1, "payload": {"cell": 4}}) == 204
    reports = server.reports("r1")
    assert [r["type"] for r in reports] == ["move", "ready"]  # ordered by wall time, then seq
    assert all("received" in r for r in reports)
    assert [r["type"] for r in json.loads(get(f"{server.base_url}/reports?run=r1")[2])] == ["move", "ready"]
    assert server.reports("other") == []


@pytest.mark.parametrize("path", ["/../server.py", "/%2e%2e/server.py", "/nope.html", "/server.py"])
def test_server_serves_only_page_files(server, path):
    with pytest.raises(urllib.error.HTTPError) as e:
        get(server.base_url + path)
    assert e.value.code == 404


@pytest.mark.parametrize("body", [b"not json", b"[1]", b'{"type": "x"}', b'{"run": "r", "type": 3}'])
def test_server_rejects_bad_reports(server, body):
    req = urllib.request.Request(f"{server.base_url}/report", body, method="POST")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=5)
    assert e.value.code == 400


def test_server_wait_predicate_timeout_and_idle(server):
    threading.Timer(0.1, lambda: post(server, {"run": "w", "type": "done"})).start()
    assert server.wait("w", lambda r: any(x["type"] == "done" for x in r), timeout=3)
    assert not server.wait("w", lambda r: False, timeout=0.2)
    assert not server.wait("w", lambda r: False, timeout=5, idle=0.2)


def test_server_validator_checks_submissions_server_side(server):
    expected = form_expected(7)
    server.expect("f", lambda report: form_validate(expected, report))
    post(server, {"run": "f", "type": "ready"})
    fields = {k: expected[k] for k in ("name", "email", "plan", "newsletter", "message")}
    post(server, {"run": "f", "type": "submit", "payload": {"fields": dict(fields, plan="Wrong")}})
    ready, submit = server.reports("f")
    assert "check" not in ready
    assert submit["check"] == {"name": True, "email": True, "plan": False, "newsletter": True, "message": True}


# --- scoring ---

def test_tictactoe_score():
    reports = [rep("ready", 0), rep("request_start", 1000), rep("move", 2000, by="X", cell=4),
               rep("game_over", 3000, result="O"), rep("game_over", 4000, result="draw"),
               rep("invalid", 4500, reason="game over"), rep("game_over", 6000, result="X")]
    s = score_tictactoe(reports)
    assert s["success"] is True
    assert s["metrics"] | {} == {"games": 3, "wins": 1, "losses": 1, "draws": 1, "seconds_to_first_win": 5.0,
                                 "moves": 1, "invalid_clicks": 1}
    lost = score_tictactoe([rep("ready"), rep("game_over", result="O")])
    assert lost["success"] is False and lost["metrics"]["seconds_to_first_win"] is None
    assert score_tictactoe([])["success"] is False


def test_reaction_score():
    trials = [rep("trial", i, rt_ms=float(t)) for i, t in enumerate([300, 200, 400, 250, 350])]
    ok = score_reaction([rep("ready", trials=5), *trials, rep("done")])
    assert ok["success"] is True
    assert (ok["metrics"]["median_ms"], ok["metrics"]["p90_ms"], ok["metrics"]["best_ms"]) == (300.0, 380.0, 200.0)
    assert score_reaction([rep("ready", trials=5), *trials, rep("false_start", trial=2)])["success"] is False
    short = score_reaction([rep("ready", trials=10), *trials])
    assert short["success"] is False and short["metrics"]["trials"] == 5


def test_whack_score():
    ready = rep("ready", windows=[1000, 500], per_level=2, targets=4)
    hits = [rep("hit", level=1, window_ms=1000, rt_ms=400.0), rep("hit", level=1, window_ms=1000, rt_ms=600.0),
            rep("hit", level=2, window_ms=500, rt_ms=300.0)]
    s = score_whack([ready, *hits, rep("miss", level=2, window_ms=500), rep("wrong", cell=1), rep("done")])
    assert s["success"] is True
    m = s["metrics"]
    assert (m["hits"], m["misses"], m["wrong_clicks"], m["best_level_cleared"], m["best_window_cleared_ms"],
            m["fastest_window_hit_ms"], m["median_reaction_ms"]) == (3, 1, 1, 1, 1000, 500, 400.0)
    assert score_whack([ready, *hits])["success"] is False  # never finished
    assert score_whack([ready, hits[0], rep("done")])["success"] is False  # 1 of 4 hit


def test_catch_score():
    ok = score_catch([rep("ready"), rep("catch"), rep("catch"), rep("miss"), rep("done", caught=2, missed=1, key_downs=9)])
    assert ok["success"] is True and ok["metrics"]["ratio"] == 0.667 and ok["metrics"]["key_downs"] == 9
    assert score_catch([rep("catch"), rep("catch")])["success"] is False  # not finished
    assert score_catch([rep("catch"), rep("miss"), rep("miss"), rep("done", caught=1, missed=2)])["success"] is False
    assert score_catch([rep("done", caught=0, missed=0)])["success"] is False


def test_form_score_uses_last_submission_and_server_check():
    good = {f: True for f in ("name", "email", "plan", "newsletter", "message")}
    bad = dict(good, email=False)
    first, last = rep("submit", 2000), rep("submit", 3000)
    first["check"], last["check"] = bad, good
    s = score_form([rep("request_start", 1000), first, last])
    assert s["success"] is True and s["metrics"]["submissions"] == 2 and s["metrics"]["seconds_to_submit"] == 2.0
    last["check"] = bad
    s = score_form([first, last])
    assert s["success"] is False and s["metrics"]["wrong_fields"] == ["email"]
    unchecked = score_form([rep("submit")])
    assert unchecked["success"] is False and unchecked["metrics"]["fields_correct"] == 0
    assert score_form([])["success"] is False


def test_form_expected_is_seeded_and_validation_normalises():
    assert form_expected(3) == form_expected(3)
    assert len({form_expected(s)["name"] for s in range(20)}) > 1
    exp = form_expected(3)
    fields = {"name": f"  {exp['name']} ", "email": exp["email"].upper(), "plan": exp["plan"],
              "newsletter": exp["newsletter"], "message": exp["message"]}
    assert all(form_validate(exp, {"type": "submit", "payload": {"fields": fields}}).values())
    assert form_validate(exp, {"type": "ready"}) is None


def test_every_task_has_a_page_and_a_formattable_request():
    for task in TASKS.values():
        params = {**task.params, "seed": "1"}
        text = task.request_text(params, task.expected(1) if task.expected else None)
        assert "{" not in text
        if task.native:
            assert task.check and task.teardown and task.app != "Google Chrome" and task.app in text
        else:
            assert (PAGES_DIR / task.page).is_file() and "Wingman bench" in text and task.score


# --- harness ---

class FakePage:
    """Stands in for a browser: opening a URL posts 'ready' for that run, like the real page does on load."""

    def __init__(self, server, ready=True):
        self.server, self.ready, self.urls = server, ready, []

    def __call__(self, url):
        self.urls.append(url)
        query = dict(p.split("=", 1) for p in url.split("?", 1)[1].split("&"))
        self.run, self.task = query["run"], query["task"]
        if self.ready:
            post(self.server, {"run": self.run, "task": self.task, "type": "ready", "seq": 0, "wall": 1, "payload": {}})


def test_run_suite_scores_from_page_reports_and_appends_jsonl(server, tmp_path):
    page = FakePage(server)

    def run_request(request, timeout):
        assert "tic tac toe" in request and timeout == TASKS["tictactoe"].timeout
        for i, result in enumerate(["O", "X"]):
            post(server, {"run": page.run, "type": "game_over", "seq": i + 1, "wall": 9e12 + i,
                          "payload": {"result": result}})
        return {"passes": 4, "brain": "fake"}

    path = tmp_path / "results.jsonl"
    results = run_suite(["tictactoe"], run_request, page, "fake-model", repeats=2, results_path=path, server=server,
                        seed=5)
    assert [r.success for r in results] == [True, True]
    assert [r.seed for r in results] == [5, 6] and "seed=5" in page.urls[0] and "difficulty=medium" in page.urls[0]
    assert results[0].metrics["wins"] == 1 and results[0].metrics["losses"] == 1
    assert results[0].info == {"passes": 4, "brain": "fake"} and results[0].label == "fake-model"
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(lines) == 2 and lines[0]["task"] == "tictactoe" and lines[0]["success"] is True
    assert load_results(path)[1].run_id == results[1].run_id


def test_run_suite_form_is_checked_against_the_runs_expected_values(server, tmp_path):
    page = FakePage(server)

    def run_request(request, timeout):
        exp = form_expected(1)
        assert f'"{exp["name"]}"' in request and f'"{exp["email"]}"' in request
        fields = {k: exp[k] for k in ("name", "email", "plan", "newsletter", "message")}
        post(server, {"run": page.run, "type": "submit", "seq": 1, "wall": 9e12, "payload": {"fields": fields}})
        return {}

    [res] = run_suite(["form"], run_request, page, "x", results_path=tmp_path / "r.jsonl", server=server)
    assert res.success is True and res.metrics["fields_correct"] == 5


def test_run_suite_records_failures_without_crashing(server, tmp_path):
    def boom(request, timeout):
        raise RuntimeError("model went away")

    [crashed] = run_suite(["reaction"], boom, FakePage(server), "x", results_path=tmp_path / "r.jsonl",
                          server=server, idle_grace=0.2)
    assert crashed.success is False and "model went away" in crashed.error
    [unready] = run_suite(["whack"], boom, FakePage(server, ready=False), "x", results_path=tmp_path / "r.jsonl",
                          server=server, ready_timeout=0.2)
    assert unready.success is False and "ready" in unready.error


def test_run_suite_starts_its_own_server_and_default_path_uses_home(tmp_path):
    assert default_results_path(tmp_path) == tmp_path / ".wingman" / "bench" / "results.jsonl"
    opened = []

    def open_url(url):
        opened.append(url)
        run = url.split("run=")[1].split("&")[0]
        req = urllib.request.Request(url.split("/catch.html")[0] + "/report",
                                     json.dumps({"run": run, "type": "ready"}).encode(), method="POST")
        urllib.request.urlopen(req, timeout=5)

    [res] = run_suite(["catch"], lambda r, t: {}, open_url, "x", home=tmp_path, idle_grace=0.2)
    assert opened and (tmp_path / ".wingman" / "bench" / "results.jsonl").exists() and res.success is False


def test_render_table_and_compare():
    def r(task, label, ok, secs, **m):
        return BenchResult(task, label, ok, m, secs, "t")

    results = [r("reaction", "a", True, 20.0, median_ms=420.0, p90_ms=600.0, false_starts=0),
               r("reaction", "a", False, 30.0, median_ms=500.0, p90_ms=700.0, false_starts=2),
               r("reaction", "b", True, 12.0, median_ms=180.0, p90_ms=220.0, false_starts=0),
               r("form", "b", True, 40.0, fields_correct=5, seconds_to_submit=38.5)]
    table = render_table(results)
    assert "| reaction | a | 1/2 | 0/2 | 25 | median_ms 460, p90_ms 650, false_starts 1 |" in table
    assert "| form | b | 1/1 | 0/1 | 40 |" in table
    cmp = compare(results, "a", "b")
    assert "| reaction | 1/2 | 1/1 | 25 | 12 | median_ms 460 -> 180" in cmp
    assert "| form | - | 1/1 | - | 40 |" in cmp


# --- page logic under node ---

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def node(script: str):
    prelude = "".join(f"const {name} = require({json.dumps(str(PAGES_DIR / f))});\n" for name, f in (
        ("Bench", "bench.js"), ("TicTacToe", "tictactoe.logic.js"), ("Reaction", "reaction.logic.js"),
        ("Whack", "whack.logic.js"), ("Catch", "catch.logic.js")))
    out = subprocess.run([NODE, "-e", prelude + script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@needs_node
def test_seeded_prng_repeats_for_the_same_seed():
    seqs = node("""
        const seq = (s) => { const r = Bench.makeRng(s); return Array.from({length: 8}, () => r.next()); };
        console.log(JSON.stringify([seq(42), seq(42), seq("42"), seq(43)]));""")
    assert seqs[0] == seqs[1] == seqs[2] and seqs[0] != seqs[3]
    assert all(0 <= v < 1 for v in seqs[0])


@needs_node
def test_js_percentile_matches_python():
    values = [512.0, 230.0, 301.0, 288.0, 410.0, 199.0, 350.0]
    js = node(f"const v = {json.dumps(values)}; console.log(JSON.stringify([Bench.median(v), Bench.percentile(v, 0.9)]));")
    assert js == pytest.approx([percentile(values, 0.5), percentile(values, 0.9)])


@needs_node
def test_tictactoe_opponents():
    r = node("""
        const T = TicTacToe;
        const play = (difficulty, seed) => {
          const rng = Bench.makeRng(seed), xr = Bench.makeRng("x" + seed);
          const b = Array(9).fill("");
          let turn = "X";
          while (!T.outcome(b)) {
            const i = turn === "X" ? xr.pick(T.empties(b)) : T.chooseMove(b, difficulty, rng);
            b[i] = turn; turn = turn === "X" ? "O" : "X";
          }
          return T.outcome(b);
        };
        const tally = (d) => { const c = {X: 0, O: 0, draw: 0}; for (let s = 0; s < 200; s++) c[play(d, s)]++; return c; };
        console.log(JSON.stringify({
          perfect: tally("perfect"), random: tally("random"),
          win: T.chooseMove(["O","O","","X","X","","","",""], "medium", Bench.makeRng(1)),
          block: T.chooseMove(["X","X","","O","","","","",""], "medium", Bench.makeRng(1)),
          outcomes: [T.outcome(["X","X","X","","","","","",""]), T.outcome(["X","O","X","X","O","O","O","X","X"]),
                     T.outcome(Array(9).fill(""))],
        }));""")
    assert r["perfect"]["X"] == 0 and r["random"]["X"] > 0
    assert (r["win"], r["block"]) == (2, 2)
    assert r["outcomes"] == ["X", "draw", None]


@needs_node
def test_reaction_state_machine():
    r = node("""
        const s = Reaction.create(2), ev = [];
        ev.push(Reaction.press(s, 0));         // start
        ev.push(Reaction.press(s, 500));       // false start
        Reaction.go(s, 1000);
        ev.push(Reaction.press(s, 1250));      // trial 1
        Reaction.go(s, 3000);
        ev.push(Reaction.press(s, 3200));      // trial 2, done
        ev.push(Reaction.press(s, 4000));      // ignored
        const rng = Bench.makeRng(9), d = Array.from({length: 200}, () => Reaction.nextDelay(rng));
        console.log(JSON.stringify({ev, s, min: Math.min(...d), max: Math.max(...d)}));""")
    assert [e["type"] for e in r["ev"]] == ["start", "false_start", "trial", "trial", "ignored"]
    assert r["ev"][2]["rt_ms"] == 250 and r["ev"][3]["done"] is True
    assert r["s"]["falseStarts"] == 1 and r["s"]["phase"] == "done"
    assert 1000 <= r["min"] and r["max"] <= 3000


@needs_node
def test_whack_schedule_and_clicks():
    r = node("""
        const sched = Whack.makeSchedule([1000, 500], 3, Bench.makeRng(4));
        const again = Whack.makeSchedule([1000, 500], 3, Bench.makeRng(4));
        const s = Whack.create(sched), ev = [];
        const t0 = Whack.show(s, 0);
        ev.push(Whack.click(s, (t0.cell + 1) % 9, 100));   // wrong
        ev.push(Whack.click(s, t0.cell, 300));             // hit
        const t1 = Whack.show(s, 1000);
        ev.push(Whack.expire(s, 2000));                    // miss
        const t2 = Whack.show(s, 3000);
        ev.push(Whack.click(s, t2.cell, 4500));            // too late: counts as a miss
        console.log(JSON.stringify({sched, same: JSON.stringify(sched) === JSON.stringify(again), ev, s}));""")
    sched = r["sched"]
    assert r["same"] and len(sched) == 6 and [t["window_ms"] for t in sched] == [1000] * 3 + [500] * 3
    assert all(a["cell"] != b["cell"] for a, b in zip(sched, sched[1:]))
    assert [e["type"] for e in r["ev"]] == ["wrong", "hit", "miss", "miss"]
    assert r["ev"][1]["rt_ms"] == 300
    assert (r["s"]["hits"], r["s"]["misses"], r["s"]["wrong"]) == (1, 2, 1)


@needs_node
def test_catch_simulation_is_deterministic_and_scores():
    r = node("""
        // A follower that steers under the lowest object catches everything on easy; standing still misses most.
        const run = (seed, follow) => {
          const s = Catch.create("easy", 20000, Bench.makeRng(seed)), events = [];
          while (!s.over) {
            let dir = 0;
            if (follow && s.objects.length) {
              const o = s.objects.reduce((a, b) => (b.y > a.y ? b : a));
              const target = o.x + Catch.SIZE / 2 - Catch.PADDLE_W / 2;
              dir = Math.abs(target - s.paddleX) < 4 ? 0 : target > s.paddleX ? 1 : -1;
            }
            events.push(...Catch.advance(s, 50, dir));
          }
          return {caught: s.caught, missed: s.missed, last: events[events.length - 1]};
        };
        console.log(JSON.stringify({a: run(1, true), b: run(1, true), idle: run(1, false)}));""")
    assert r["a"] == r["b"]
    assert r["a"]["last"]["type"] == "done" and r["a"]["missed"] == 0 and r["a"]["caught"] >= 10
    assert r["idle"]["missed"] > r["idle"]["caught"]


# --- opening and closing pages in Chrome ---

from wingman.bench import chrome, harness  # noqa: E402
from wingman.bench.chrome import ChromePages  # noqa: E402


class FakeChrome:
    """Plays the AppleScript side: windows of tabs, each tab (id, url). `stuck` URLs refuse to close."""

    def __init__(self, running=True, windows=None):
        self.running = running
        self.windows = windows if windows is not None else {}  # window id -> [[tab id, url], ...]
        self.next_id = 1000
        self.calls, self.commands, self.stuck = [], [], set()

    def _new_id(self):
        self.next_id += 1
        return self.next_id

    def osa(self, script, *args):
        self.calls.append((script, args))
        if script == chrome.IS_RUNNING:
            return "true" if self.running else "false"
        if script == chrome.OPEN_WINDOW:
            wid, tid = self._new_id(), self._new_id()
            self.windows[wid] = [[tid, args[0]]]
            return f"{wid} {tid}"
        if script == chrome.CLOSE_TAB_ID:
            tabs = self.windows.get(int(args[0]), [])
            tab = next((t for t in tabs if t[0] == int(args[1])), None)
            if tab is None:
                return "0"
            self._close(int(args[0]), tab)
            return "1"
        if script == chrome.TABS_MATCHING:
            mode, needle, action = args
            n = 0
            for wid in list(self.windows):
                for tab in list(self.windows.get(wid, [])):
                    if (needle in tab[1]) if mode == "contains" else tab[1].startswith(needle):
                        n += 1
                        if action == "close":
                            self._close(wid, tab)
            return str(n)
        raise AssertionError("unknown script")

    def _close(self, wid, tab):
        if tab[1] in self.stuck:
            return
        self.windows[wid].remove(tab)
        if not self.windows[wid]:
            del self.windows[wid]

    def run(self, argv):
        self.commands.append(argv)

    def urls(self):
        return sorted(url for tabs in self.windows.values() for _, url in tabs)


def chrome_with(fake, logs=None):
    return ChromePages(fake.osa, fake.run, (logs if logs is not None else []).append)


def test_applescript_takes_values_as_arguments_and_checks_every_tab():
    for script in (chrome.IS_RUNNING, chrome.OPEN_WINDOW, chrome.TABS_MATCHING, chrome.CLOSE_TAB_ID):
        assert script.startswith("on run argv") and 'application id "com.google.Chrome"' in script
        assert "127.0.0.1" not in script and "run=" not in script
    t = chrome.TABS_MATCHING
    assert "every tab of w" in t and "active tab" not in t  # all tabs, not only the active one
    assert "(count of tabs of w) is 1" in t and "close w" in t and "close tab id" in t
    # Chrome's own terms ("mode" is a window property) must not be used as variable names inside the tell block
    assert "set mode " not in t and "matchMode" in t
    assert "make new window" in chrome.OPEN_WINDOW and "set URL of active tab of w to item 1 of argv" in chrome.OPEN_WINDOW


def test_open_uses_the_running_chrome_and_falls_back_to_open_a():
    fake = FakeChrome()
    pages = chrome_with(fake)
    assert pages.open("http://127.0.0.1:5/a.html?run=r1") == ("1001", "1002")
    assert fake.commands == [] and pages.opened == {"http://127.0.0.1:5/a.html?run=r1": ("1001", "1002")}
    off = FakeChrome(running=False)
    assert chrome_with(off).open("http://127.0.0.1:5/a.html?run=r2") is None
    assert off.commands == [["open", "-a", "Google Chrome", "http://127.0.0.1:5/a.html?run=r2"]]  # never -n


def test_close_closes_only_that_runs_tabs_in_every_window():
    mine = "http://127.0.0.1:5/whack.html?run=r1&task=whack"
    fake = FakeChrome(windows={1: [[11, "https://mail.example/inbox"], [12, mine]],  # not the active tab
                               2: [[21, "https://news.example"]]})
    pages = chrome_with(fake)
    assert pages.close("run=r1") == 1
    assert fake.urls() == ["https://mail.example/inbox", "https://news.example"] and set(fake.windows) == {1, 2}


def test_close_finds_the_opened_tab_by_id_even_after_it_navigated_and_closes_a_lone_window():
    fake = FakeChrome(windows={1: [[11, "https://mail.example"]]})
    pages = chrome_with(fake)
    wid, tid = pages.open("http://127.0.0.1:5/form.html?run=r9")
    fake.windows[int(wid)][0][1] = "https://somewhere.else/"  # the agent navigated the page away
    assert pages.close("run=r9") == 1
    assert fake.urls() == ["https://mail.example"] and pages.opened == {}


def test_close_warns_when_a_tab_survives_and_does_nothing_when_chrome_is_not_running():
    url = "http://127.0.0.1:5/catch.html?run=r3"
    fake = FakeChrome(windows={1: [[11, url], [12, "https://x.example"]]})
    fake.stuck.add(url)
    logs = []
    chrome_with(fake, logs).close("run=r3")
    assert any("still open" in line and "run=r3" in line for line in logs)
    off = FakeChrome(running=False, windows={1: [[11, url]]})
    assert chrome_with(off).close("run=r3") == 0 and [c[0] for c in off.calls] == [chrome.IS_RUNNING]


def test_sweep_closes_only_tabs_under_the_servers_own_origin():
    fake = FakeChrome(windows={1: [[11, "http://127.0.0.1:5/a.html?run=x"], [12, "http://127.0.0.1:55/other"]],
                               2: [[21, "http://127.0.0.1:5/b.html?run=y"]], 3: [[31, "https://keep.example"]]})
    pages = chrome_with(fake)
    assert pages.sweep("http://127.0.0.1:5/") == 2
    assert fake.urls() == ["http://127.0.0.1:55/other", "https://keep.example"]
    assert pages.sweep("https://keep.example/") == 0 and "https://keep.example" in fake.urls()


def test_harness_chrome_hooks_close_by_run_marker(monkeypatch):
    fake = FakeChrome()
    monkeypatch.setattr(harness, "CHROME", chrome_with(fake))
    harness.open_in_new_chrome_window("http://127.0.0.1:5/a.html?run=abc123&task=t")
    harness.open_in_new_chrome_window("http://127.0.0.1:5/a.html?run=abc1234&task=t")
    harness.close_chrome_windows_with("abc123")
    assert fake.urls() == ["http://127.0.0.1:5/a.html?run=abc1234&task=t"]  # a longer run id is another run
    harness.sweep_chrome_tabs("http://127.0.0.1:5/")
    assert fake.urls() == []


def test_run_task_records_open_url_errors_scales_timeouts_keeps_artifacts_and_sweeps(server, tmp_path):
    def broken_open(url):
        raise OSError("Chrome is not installed")

    closed, swept = [], []
    [res] = run_suite(["reaction"], lambda r, t: {}, broken_open, "x", results_path=tmp_path / "r.jsonl",
                      server=server, close_page=closed.append, sweep=swept.append)
    assert res.success is False and "open_url raised OSError: Chrome is not installed" in res.error
    assert closed == [res.run_id] and swept == [server.base_url + "/"]

    page, timeouts = FakePage(server), []

    def run_request(request, timeout):
        timeouts.append(timeout)
        return {"kept": "/tmp/runs/01-reaction-seed1"}

    [res] = run_suite(["reaction"], run_request, page, "x", results_path=tmp_path / "r.jsonl", server=server,
                      idle_grace=0.1, timeout_scale=2.5)
    assert timeouts == [TASKS["reaction"].timeout * 2.5] and res.kept == "/tmp/runs/01-reaction-seed1"
    assert json.loads((tmp_path / "r.jsonl").read_text().splitlines()[-1])["kept"] == res.kept


def test_close_errors_are_logged_and_the_sweep_is_on_only_when_pages_are_closed(server, tmp_path, monkeypatch):
    swept = []
    monkeypatch.setattr(harness, "sweep_chrome_tabs", swept.append)
    logs = []

    def bad_close(run_id):
        raise RuntimeError("osascript failed")

    run_suite(["reaction"], lambda r, t: {}, FakePage(server), "x", results_path=tmp_path / "r.jsonl",
              server=server, idle_grace=0.1, close_page=bad_close, log=logs.append)
    assert swept == [server.base_url + "/"] and any("could not close its page" in line for line in logs)
    run_suite(["reaction"], lambda r, t: {}, FakePage(server), "x", results_path=tmp_path / "r.jsonl",
              server=server, idle_grace=0.1)
    assert len(swept) == 1


# --- judging the last finished game ---

def test_whack_is_judged_on_the_last_finished_game_and_shows_the_first():
    ready = rep("ready", per_level=2, targets=4)
    poor = [rep("start", game=1), rep("hit", level=1, window_ms=1000, rt_ms=900.0),
            *[rep("miss", level=lv, window_ms=500) for lv in (1, 2, 2)], rep("done")]
    perfect = [rep("start", game=2), *[rep("hit", level=lv, window_ms=w, rt_ms=200.0)
                                       for lv, w in ((1, 1000), (1, 1000), (2, 500), (2, 500))], rep("done")]
    s = score_whack([ready, *poor, *perfect])
    m = s["metrics"]
    assert s["success"] is True
    assert (m["hits"], m["misses"], m["games"], m["first_game_hits"], m["first_game_misses"]) == (4, 0, 2, 1, 3)
    assert m["best_level_cleared"] == 2
    unfinished_third = [rep("start", game=3), rep("miss", level=1, window_ms=1000)]
    assert score_whack([ready, *poor, *perfect, *unfinished_third])["metrics"]["hits"] == 4  # last FINISHED game
    s = score_whack([ready, *perfect[:3]])  # only an unfinished game: judged on it, not a success
    assert s["success"] is False and s["metrics"]["hits"] == 2 and s["metrics"]["games"] == 1


def test_catch_is_judged_on_the_last_finished_game():
    first = [rep("start", game=1), rep("catch"), rep("miss"), rep("done", caught=4, missed=25, key_downs=0)]
    second = [rep("start", game=2), rep("catch"), rep("done", caught=20, missed=9, key_downs=40)]
    s = score_catch([rep("ready"), *first, *second])
    m = s["metrics"]
    assert s["success"] is True and (m["caught"], m["missed"], m["key_downs"], m["games"]) == (20, 9, 40, 2)
    assert (m["first_game_caught"], m["first_game_missed"]) == (4, 25)
    assert score_catch([rep("ready"), *second, *first])["success"] is False


def test_reaction_is_judged_on_the_last_finished_game():
    sloppy = [rep("start", game=1), rep("false_start", trial=1), *[rep("trial", rt_ms=900.0)] * 3, rep("done")]
    clean = [rep("start", game=2), *[rep("trial", rt_ms=float(t)) for t in (60, 50, 70)], rep("done")]
    s = score_reaction([rep("ready", trials=3), *sloppy, *clean])
    m = s["metrics"]
    assert s["success"] is True and (m["false_starts"], m["median_ms"], m["games"]) == (0, 60.0, 2)
    assert (m["first_game_false_starts"], m["first_game_median_ms"]) == (1, 900.0)
    assert score_reaction([rep("ready", trials=3), *clean, *sloppy])["success"] is False


def test_server_takes_a_burst_of_reports_without_resetting_connections(server):
    errors = []

    def one(i):
        try:
            post(server, {"run": "burst", "type": "e", "seq": i})
        except Exception as e:  # noqa: BLE001 - collected and asserted below
            errors.append(e)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(60)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and len(server.reports("burst")) == 60


# --- native-app tasks (Calculator, TextEdit) ---

from wingman.bench import native  # noqa: E402
from dataclasses import replace  # noqa: E402

from wingman.bench.tasks import Task  # noqa: E402
from wingman.perception import Element  # noqa: E402


class FakeMac:
    """Calculator and TextEdit as far as the native tasks see them, with the real apps' habits: a TextEdit script
    sent while TextEdit is not running launches it (with its own "Untitled"); a quit with a modified document open
    does not go through."""

    def __init__(self, calc_running=False, textedit_docs=None):
        self.pids = {native.CALCULATOR: 11 if calc_running else None,
                     native.TEXTEDIT: 22 if textedit_docs is not None else None}
        self.display, self.expression = "123", "41 × 3"
        self.windows = {}  # window id -> [name, text, modified]
        self.next_wid = 100
        for name, text in (textedit_docs or {}).items():
            self._new(name, text)
        self.events = []
        self.refuse_quit = set()     # bundles whose quit does nothing
        self.stuck = set()           # window ids whose close does nothing
        self.fail_reads = 0          # WINDOW_TEXT fails this many times
        self.launched_by_script = 0

    def _new(self, name, text=""):
        self.next_wid += 1
        self.windows[str(self.next_wid)] = [name, text, bool(text)]
        return str(self.next_wid)

    def _free_name(self):
        names, n = {w[0] for w in self.windows.values()}, 1
        while (f"Untitled {n}" if n > 1 else "Untitled") in names:
            n += 1
        return f"Untitled {n}" if n > 1 else "Untitled"

    def docs(self):
        return {w[0]: w[1] for w in self.windows.values()}

    def type_into(self, name, text):
        w = next(w for w in self.windows.values() if w[0] == name)
        w[1], w[2] = text, True

    def running_pid(self, bundle):
        return self.pids[bundle]

    def launch(self, bundle):
        self.events.append(("launch", bundle))
        self.pids[bundle] = 11 if bundle == native.CALCULATOR else 22
        if bundle == native.CALCULATOR:
            self.display, self.expression = "0", ""
        else:
            self._new(self._free_name())  # TextEdit opens one by itself

    def activate(self, bundle):
        self.events.append(("activate", bundle))

    def quit(self, bundle):
        self.events.append(("quit", bundle))
        if bundle in self.refuse_quit:
            return
        if bundle == native.TEXTEDIT and any(w[2] for w in self.windows.values()):
            raise RuntimeError("osascript did not answer within 10s (a dialog may be open)")
        self.pids[bundle] = None
        if bundle == native.TEXTEDIT:
            self.windows.clear()

    def elements(self, pid):
        if pid != self.pids[native.CALCULATOR]:
            return []
        els = [Element(1, "AXStaticText", native.DISPLAY_LABEL, self.display, 0, 0, 10, 10, interactive=False)]
        if self.expression:
            els.insert(0, Element(2, "AXStaticText", native.EXPRESSION_LABEL, self.expression, 0, 0, 10, 10))
        clear = "Clear" if self.display != "0" else "All Clear"
        return els + [Element(3, "AXButton", clear, "", 0, 0, 10, 10)]

    def press(self, el):
        self.events.append(("press", el.label))
        if el.label == "Clear":
            self.display = "0"
        elif el.label == "All Clear":
            self.display, self.expression = "0", ""
        return True

    def osa(self, script, *args, timeout=20):
        if self.pids[native.TEXTEDIT] is None:  # what real AppleScript does: launch TextEdit to run the script
            self.launched_by_script += 1
            self.launch(native.TEXTEDIT)
        if script == native.NEW_DOCUMENT:
            wid = self._new(self._free_name())
            return f"{wid}\t{self.windows[wid][0]}"
        if script == native.DOCUMENT_WINDOWS:
            return "".join(f"{wid}\t{w[0]}\n" for wid, w in self.windows.items())
        if script == native.WINDOW_TEXT:
            if self.fail_reads:
                self.fail_reads -= 1
                raise RuntimeError("osascript failed: AppleEvent timed out")
            return self.windows[args[0]][1]
        if script == native.CLOSE_WINDOW:
            self.events.append(("close", args[0]))
            if args[0] not in self.windows:
                return "0"
            if args[0] not in self.stuck:
                del self.windows[args[0]]
            return "1"
        raise AssertionError(script)

    def sleep(self, seconds):
        pass


@pytest.mark.parametrize("text, value", [("4,042", "4042"), ("4 042", "4042"), ("4042.0", "4042.0"), ("\u221212", "-12"),
                                         ("1,347,333.33333333…", None), ("Error", None), (None, None)])
def test_display_numbers_are_parsed(text, value):
    got = native.parse_number(text)
    assert (str(got) if got is not None else None) == value


CALC_CTX = {"a": 47, "b": 86, "answer": 4042}


def test_calc_from_cold_clears_reads_and_quits_only_what_it_launched():
    mac = FakeMac()
    ctx = {"seed": 1, "expected": CALC_CTX}
    assert native.calc_setup(ctx, mac).startswith("launched Calculator")
    assert ctx["launched"] and ctx["display_before"] == "0" and ("activate", native.CALCULATOR) in mac.events
    mac.display, mac.expression = "4,042", "47 × 86"
    s = native.calc_check(ctx, mac)
    assert s["success"] and s["metrics"]["display"] == "4,042" and s["metrics"]["last_expression"] == "47 × 86"
    mac.display = "4,042.0"
    assert native.calc_check(ctx, mac)["success"]
    assert native.calc_teardown(ctx, mac) == "quit Calculator" and mac.running_pid(native.CALCULATOR) is None


def test_calc_already_running_is_cleared_but_never_quit_and_a_wrong_answer_fails():
    mac = FakeMac(calc_running=True)
    ctx = {"seed": 1, "expected": CALC_CTX}
    native.calc_setup(ctx, mac)
    assert not ctx["launched"] and ("press", "Clear") in mac.events and mac.display == "0" and mac.expression == ""
    mac.display = "4,128"
    s = native.calc_check(ctx, mac)
    assert not s["success"] and s["metrics"]["abs_error"] == 86.0
    assert native.calc_teardown(ctx, mac) == "left Calculator running (it was running before)"
    assert ("quit", native.CALCULATOR) not in mac.events
    mac.pids[native.CALCULATOR] = None  # the agent quit it
    s = native.calc_check(ctx, mac)
    assert not s["success"] and s["metrics"]["display"] is None and s["metrics"]["app_running"] is False
    assert "was quit during the run" in native.calc_teardown(ctx, mac)


def test_calc_teardown_retries_a_quit_and_reports_a_calculator_that_stays():
    mac = FakeMac()
    ctx = {"seed": 1, "expected": CALC_CTX}
    native.calc_setup(ctx, mac)
    mac.refuse_quit.add(native.CALCULATOR)
    with pytest.raises(native.TeardownIncomplete, match="still running after two quits"):
        native.calc_teardown(ctx, mac)
    assert mac.events.count(("quit", native.CALCULATOR)) == 2


TE_LINES = {"line1": "Green river", "line2": "Quiet ocean"}


def test_textedit_from_cold_owns_the_launch_document_closes_by_window_and_quits():
    mac = FakeMac()
    ctx = {"seed": 1, "expected": TE_LINES}
    note = native.textedit_setup(ctx, mac)
    assert ctx["launched"] and list(ctx["created"].values()) == ["Untitled", "Untitled 2"]
    assert ctx["document"] == "Untitled 2" and "launched TextEdit" in note and "Untitled 2" in note
    mac.type_into("Untitled", "Apple yellow,")  # the agent also typed into the launch document
    mac.type_into("Untitled 2", "Green river  \r\nQuiet ocean\n\n")
    s = native.textedit_check(ctx, mac)
    assert s["success"] and s["metrics"]["similarity"] == 1.0 and s["metrics"]["read_error"] == ""
    assert native.textedit_teardown(ctx, mac) == "closed 2 documents, quit TextEdit"
    assert mac.windows == {} and mac.running_pid(native.TEXTEDIT) is None


def test_textedit_never_touches_the_users_documents_even_one_with_the_same_name_later():
    mac = FakeMac(textedit_docs={"Untitled": "my notes", "Report.rtf": "draft"})
    ctx = {"seed": 1, "expected": TE_LINES}
    native.textedit_setup(ctx, mac)
    assert not ctx["launched"] and list(ctx["created"].values()) == ["Untitled 2"]
    mac.type_into("Untitled 2", "Green river\nQuiet oce")
    s = native.textedit_check(ctx, mac)
    assert not s["success"] and 0.8 < s["metrics"]["similarity"] < 1
    note = native.textedit_teardown(ctx, mac)
    assert note == "closed 1 document, left TextEdit running (it was running before)"
    assert mac.docs() == {"Untitled": "my notes", "Report.rtf": "draft"} and ("quit", native.TEXTEDIT) not in mac.events
    mac._new("Untitled 2", "someone else's new document")  # the name comes back on another window
    native.textedit_teardown(ctx, mac)  # a second tear-down closes nothing by name
    assert "Untitled 2" in mac.docs()


def test_textedit_check_and_teardown_never_launch_textedit_again():
    mac = FakeMac()
    ctx = {"seed": 1, "expected": TE_LINES}
    native.textedit_setup(ctx, mac)
    mac.pids[native.TEXTEDIT], mac.windows = None, {}  # the agent quit TextEdit
    s = native.textedit_check(ctx, mac)
    assert not s["success"] and s["metrics"]["document_found"] is False and "not running" in s["metrics"]["read_error"]
    assert native.textedit_teardown(ctx, mac) == "TextEdit is not running; nothing to close"
    assert mac.launched_by_script == 0 and mac.running_pid(native.TEXTEDIT) is None


def test_textedit_check_retries_a_failed_read_and_keeps_the_error_when_it_stays():
    mac = FakeMac(textedit_docs={})
    ctx = {"seed": 1, "expected": TE_LINES}
    native.textedit_setup(ctx, mac)
    mac.type_into(ctx["document"], "Green river\nQuiet ocean")
    mac.fail_reads = 1
    assert native.textedit_check(ctx, mac)["success"]
    mac.fail_reads = 2
    s = native.textedit_check(ctx, mac)
    assert not s["success"] and "timed out" in s["metrics"]["read_error"]
    del mac.windows[ctx["window"]]  # the agent closed it
    s = native.textedit_check(ctx, mac)
    assert s["metrics"]["read_error"] == "the task's document window is gone"


def test_textedit_teardown_retries_and_reports_what_is_left():
    mac = FakeMac()
    ctx = {"seed": 1, "expected": TE_LINES}
    native.textedit_setup(ctx, mac)
    mac.type_into(ctx["document"], "typed")
    mac.stuck.add(ctx["window"])
    with pytest.raises(native.TeardownIncomplete) as e:
        native.textedit_teardown(ctx, mac)
    assert f"still open: Untitled 2 (window {ctx['window']})" in str(e.value)
    assert mac.events.count(("close", ctx["window"])) == 2 and ("quit", native.TEXTEDIT) not in mac.events
    mac.stuck.clear()
    assert native.textedit_teardown(ctx, mac).endswith("quit TextEdit")


def test_textedit_teardown_does_not_quit_over_other_documents_or_a_refused_quit():
    mac = FakeMac()
    ctx = {"seed": 1, "expected": TE_LINES}
    native.textedit_setup(ctx, mac)
    mac._new("Notes from the agent", "x")  # a document set-up did not create
    with pytest.raises(native.TeardownIncomplete, match="other documents are open: Notes from the agent"):
        native.textedit_teardown(ctx, mac)
    assert mac.docs() == {"Notes from the agent": "x"} and ("quit", native.TEXTEDIT) not in mac.events

    mac = FakeMac()
    ctx = {"seed": 1, "expected": TE_LINES}
    native.textedit_setup(ctx, mac)
    mac.refuse_quit.add(native.TEXTEDIT)  # the "User canceled" state seen on the real app
    with pytest.raises(native.TeardownIncomplete, match="still running after two quits"):
        native.textedit_teardown(ctx, mac)


def test_native_tasks_are_seeded_and_name_their_app():
    assert native.calc_expected(4) == native.calc_expected(4) != native.calc_expected(5)
    assert native.textedit_expected(4) == native.textedit_expected(4)
    assert (TASKS["calc"].app, TASKS["textedit"].app, TASKS["tictactoe"].app) == ("Calculator", "TextEdit",
                                                                                   "Google Chrome")
    calc = TASKS["calc"].request_text({"seed": "1"}, native.calc_expected(1))
    e = native.calc_expected(1)
    assert calc == f"In Calculator, work out {e['a']} times {e['b']} and leave the result on the display."


def native_task(events, setup=None, check=None):
    def default_setup(ctx):
        events.append(("setup", ctx["seed"], ctx["expected"]))
        ctx["made"] = "doc"
        return "made doc"

    def default_check(ctx):
        events.append(("check", ctx.get("made")))
        return {"success": True, "metrics": {"read": "4,042"}}

    return Task("native-x", "", "Work out {a}.", 60, None, expected=lambda seed: {"a": seed * 10}, app="Calculator",
                setup=setup or default_setup, check=check or default_check,
                teardown=lambda ctx: events.append(("teardown", ctx.get("made"))) or "closed doc")


def test_harness_runs_native_tasks_setup_request_check_teardown(tmp_path, monkeypatch):
    events, opened = [], []
    monkeypatch.setitem(TASKS, "native-x", native_task(events))

    def run_request(request, timeout):
        events.append(("request", request, timeout))
        return {"kept": "/k"}

    [res] = run_suite(["native-x"], run_request, opened.append, "lbl", results_path=tmp_path / "r.jsonl", seed=3,
                      timeout_scale=2)
    assert opened == []  # no page, no server round trip
    assert events == [("setup", 3, {"a": 30}), ("request", "Work out 30.", 120), ("check", "doc"),
                      ("teardown", "doc")]
    assert res.success and res.metrics == {"read": "4,042"} and res.kept == "/k" and res.request == "Work out 30."
    assert (res.setup, res.teardown, res.teardown_error) == ("made doc", "closed doc", "")
    assert json.loads((tmp_path / "r.jsonl").read_text())["task"] == "native-x"
    assert "| native-x | lbl | 1/1 | 0/1 |" in render_table([res])


def test_harness_native_failures_still_tear_down(tmp_path, monkeypatch):
    events = []

    def bad_setup(ctx):
        ctx["made"] = "half"
        raise RuntimeError("TextEdit did not start")

    monkeypatch.setitem(TASKS, "native-x", native_task(events, setup=bad_setup))
    [res] = run_suite(["native-x"], lambda r, t: events.append("request") or {}, lambda u: None, "x",
                      results_path=tmp_path / "r.jsonl")
    assert "setup raised RuntimeError: TextEdit did not start" in res.error and "request" not in events
    assert events[-1] == ("teardown", "half")

    events.clear()

    def bad_check(ctx):
        raise RuntimeError("cannot read")

    monkeypatch.setitem(TASKS, "native-x", native_task(events, check=bad_check))

    def crash(request, timeout):
        raise OSError("agent died")

    [res] = run_suite(["native-x"], crash, lambda u: None, "x", results_path=tmp_path / "r.jsonl")
    assert "run_request raised OSError" in res.error and "check raised RuntimeError" in res.error
    assert not res.success and events[-1] == ("teardown", "doc")


def test_harness_records_an_incomplete_teardown_without_touching_the_result(tmp_path, monkeypatch):
    events, logs = [], []
    task = native_task(events)

    def stuck(ctx):
        raise native.TeardownIncomplete("closed 1 document; still open: Untitled 2 (window 7)")

    monkeypatch.setitem(TASKS, "native-x", replace(task, teardown=stuck))
    [res] = run_suite(["native-x"], lambda r, t: {}, lambda u: None, "x", results_path=tmp_path / "r.jsonl",
                      log=logs.append)
    assert res.success and res.error == "" and "still open: Untitled 2" in res.teardown_error
    assert any("tear-down incomplete" in line for line in logs)
    assert json.loads((tmp_path / "r.jsonl").read_text())["teardown_error"] == res.teardown_error


# --- time limits and an agent that does not act ---

from wingman.bench.harness import NOT_ACTING, agent_did_not_act  # noqa: E402


def test_routine_tasks_have_room_for_repairs_and_quick_tasks_keep_their_limits():
    for tid in ("reaction", "whack", "tictactoe", "tictactoe-random", "catch"):
        assert TASKS[tid].timeout == 420, tid
    assert (TASKS["form"].timeout, TASKS["calc"].timeout, TASKS["textedit"].timeout) == (180, 120, 180)


@pytest.mark.parametrize("info, page_events, idle", [
    ({"passes": 0, "actions": 0}, 0, True),
    ({"passes": 0, "actions": 0, "used_saved_skill": False, "used_skills": [], "fast_path": False}, None, True),
    ({"passes": 1, "actions": 0}, 0, False),
    ({"passes": 0, "actions": 3}, 0, False),
    ({"passes": 0, "actions": 0, "used_saved_skill": True}, 0, False),  # a saved skill replayed at once
    ({"passes": 0, "actions": 0, "fast_path": True}, 0, False),
    ({"passes": 0, "actions": 0}, 4, False),  # the page saw something happen: trust the page
    ({}, 0, False),                            # an agent without counters is not judged
])
def test_agent_did_not_act_is_judged_on_its_own_counters(info, page_events, idle):
    assert agent_did_not_act(info, page_events) is idle


def test_timed_out_is_recorded_and_shown(server, tmp_path):
    [res] = run_suite(["reaction"], lambda r, t: {"passes": 9, "actions": 40, "timed_out": True}, FakePage(server),
                      "x", results_path=tmp_path / "r.jsonl", server=server, idle_grace=0.1)
    assert res.timed_out is True and res.error == ""
    assert json.loads((tmp_path / "r.jsonl").read_text())["timed_out"] is True
    assert "| reaction | x | 0/1 | 1/1 |" in render_table([res])


def test_a_dead_agent_is_flagged_and_the_suite_stops_after_two(server, tmp_path):
    calls, logs = [], []

    def dead(request, timeout):
        calls.append(request)
        return {"passes": 0, "actions": 0, "used_saved_skill": False, "timed_out": False}

    results = run_suite(["reaction", "whack", "catch", "tictactoe"], dead, FakePage(server), "x",
                        results_path=tmp_path / "r.jsonl", server=server, idle_grace=0.1, log=logs.append)
    assert [r.task for r in results] == ["reaction", "whack"] and len(calls) == 2
    assert all(r.error == NOT_ACTING and not r.success for r in results)
    assert sum("did not act" in line and "⚠️" in line for line in logs) == 2
    assert any(line.startswith("⛔ aborting the suite") and "not run: catch, tictactoe" in line for line in logs)
    assert len((tmp_path / "r.jsonl").read_text().splitlines()) == 2


def test_one_idle_result_between_real_ones_does_not_stop_the_suite(server, tmp_path):
    infos = iter([{"passes": 0, "actions": 0}, {"passes": 5, "actions": 12}, {"passes": 0, "actions": 0}])
    results = run_suite(["reaction", "whack", "catch"], lambda r, t: next(infos), FakePage(server), "x",
                        results_path=tmp_path / "r.jsonl", server=server, idle_grace=0.1)
    assert [r.error for r in results] == [NOT_ACTING, "", NOT_ACTING]


def test_a_native_task_whose_agent_did_not_act_is_flagged(tmp_path, monkeypatch):
    events = []
    failing = native_task(events, check=lambda ctx: {"success": False, "metrics": {"read": "0"}})
    monkeypatch.setitem(TASKS, "native-x", failing)
    [res] = run_suite(["native-x"], lambda r, t: {"passes": 0, "actions": 0}, lambda u: None, "x",
                      results_path=tmp_path / "r.jsonl")
    assert res.error == NOT_ACTING and events[-1] == ("teardown", "doc")
    monkeypatch.setitem(TASKS, "native-x", native_task(events))  # the app shows it done: the counters are wrong
    [res] = run_suite(["native-x"], lambda r, t: {"passes": 0, "actions": 0}, lambda u: None, "x",
                      results_path=tmp_path / "r.jsonl")
    assert res.success and res.error == ""
    monkeypatch.setitem(TASKS, "native-x", failing)
    [res] = run_suite(["native-x"], lambda r, t: {"passes": 0, "actions": 0, "used_skills": ["calc_times"]},
                      lambda u: None, "x", results_path=tmp_path / "r.jsonl")
    assert res.error == ""
