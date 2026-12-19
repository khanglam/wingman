"""The engine's session around the loop (engine.py): logs and records, the target window (named in the request,
re-established after a take-over or resume) and the guard on your own pages, failures and pauses, long tasks'
upkeep, and the end of a task."""

from __future__ import annotations

import os
import time

from wingman.actions import POINTER_KINDS, Action
from wingman.live import events as ev
from wingman.live.engine_parts import (PASSING_FAILURE, RECENT_CAP, RECENT_KEEP, REQUESTS_CAP, NEW_TAB_KEYS,
                                       TAB_ROLES, _named_app, _outcome, _quoted_title, _result_text, _short_text,
                                       _window_name)
from wingman.live.words import plain
from wingman.memory import RunLog
from wingman.perception import TEXT_INPUT_ROLES, Element, Observation, resize_to_width
from wingman.runs import run_dir, write_attempts


RERUN = ("To run it without a question, name the app in the request (“in TextEdit, …”), or run wingman run in a "
         "terminal so you can answer.")


class TaskSession:
    """Engine methods for the session around one task's loop."""

    # ------------------------------------------------------------------ logs

    def _log(self, line: str) -> None:
        self._out(line)
        self._log_file(line)

    def _write_event(self, record: dict) -> None:
        if self.run_log:
            try:
                self.run_log.write(record)
            except OSError:
                pass

    def _open_run(self, request: str) -> None:
        """A folder for this task's run log, unless the caller keeps one (the benchmark) or keep_runs is 0."""
        if self.pinned_log or self.s.keep_runs <= 0 or self.s.home is None:
            return
        try:
            self.run_dir = run_dir(self.s.home / "runs", request, self.s.keep_runs)
        except OSError as e:
            self.run_dir, self._run_log = None, None
            self._out(f"⚠️  no run log for this task: {e}")
            return
        self._run_log = RunLog(self.run_dir / "run.jsonl")
        self.record_event({"event": "task_start", "request": request})
        self._notify({"event": "run_dir", "path": str(self.run_dir)})  # the panel's "Open log"
        self.events(ev.RunDir(path=str(self.run_dir)))

    @property
    def run_log(self):
        return self._run_log

    @run_log.setter
    def run_log(self, log) -> None:
        """A run log set by a caller is kept for every task (no folder of its own per task)."""
        self._run_log = log
        self.pinned_log = log is not None

    def detail(self, line: str) -> None:
        """A line for agent.log only (ids, lanes, timings, whole texts): the transcript stays plain."""
        self._log_file(line)
        try:
            self.on_detail(line)
        except Exception:  # noqa: BLE001
            pass

    def _log_file(self, line: str) -> None:
        if self.writes_agent_log and self.run_dir is not None and not self.pinned_log:
            try:
                with (self.run_dir / "agent.log").open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    def record_event(self, record: dict) -> None:
        """One line in the run log (e.g. each routine attempt), for finding out later what happened. The panel hears
        of it too (on_event)."""
        self._notify(record)
        if self.run_log:
            try:
                self.run_log.write(record)
            except OSError as e:
                self.log(f"⚠️  could not write the run log: {e}")

    def rule_fired(self, name: str, what: str = "") -> None:
        """A rule over the model's reply acted (events.RuleFired): the run log counts them, by name, per run."""
        self.events(ev.RuleFired(name=name, what=what[:160], pass_no=self._pass_no))

    def _notify(self, record: dict) -> None:
        """A record for the legacy timeline (on_event); parts that do not publish typed events yet are translated
        (events.from_legacy). A UI hiccup must not stop the agent."""
        try:
            self.on_event(dict(record))
        except Exception:  # noqa: BLE001
            pass
        try:
            typed = ev.from_legacy(record)
        except Exception:  # noqa: BLE001
            typed = None
        if typed is not None:
            self.events(typed)

    def _status(self, state: str, detail: str) -> None:
        self.doing = f"{state}: {detail}" if detail else state
        try:
            self.on_status(state, detail)
        except Exception:  # noqa: BLE001 - a UI hiccup must not stop the agent
            pass
        self.events(ev.Status(state=state, detail=detail))

    def _confirm_with(self, ask):
        """The confirmation, with its Confirm / Confirmed events. True / False as he answered; None when nobody
        answered in time (a "not now": never remembered, place._app_choice). asks_him: whether a person answers it
        (the panel, a dialog), not a harness or a test that says yes by itself."""
        def confirm(description: str, reason: str) -> bool | None:
            if not self.can_ask:  # `wingman run` with no terminal: no dialog; the task ends with the question
                self._unanswerable(description)
                return None
            self.events(ev.Confirm(question=description, reason=reason))
            answer = ask(description, reason)
            ok = None if answer is None else bool(answer)
            self.events(ev.Confirmed(ok=bool(ok)))
            return ok
        confirm.asks_him = getattr(ask, "asks_him", False)
        return confirm

    def _unanswerable(self, question: str) -> None:
        """A question nobody can answer (`wingman run` with no terminal): the task ends at once with the question as
        its ending and one line on how to run it so it needs none (the command exits 2)."""
        if not self.task_active:
            return
        self.unanswered = True
        self._end_task(f"🛑 {question}")
        self.log(f"   {RERUN}")

    def _human_check(self, line: str) -> None:
        """The runner met a human-verification check: the task ends with its line (never as if you pressed Esc)."""
        self._end_task(f"🛑 {line}")


    def current_title(self) -> str:
        """The target window's title as it is now (a tab that navigated has a new one), kept in target_title: the
        pinned window's, else the app's front window's."""
        pinned = self._working_title_now()
        if pinned is not None:
            if pinned != _window_name(self.target_title):
                self.target_title = pinned
            return self.target_title
        if self.desktop is not None:  # no window pinned: no other window's title is read (it may be his)
            if self.working.number is None:
                self.target_title = ""
            return self.target_title
        if self.windows is not None and self.target_pid is not None:
            try:
                titles = self.windows.titles(self.target_pid)[:1]
            except Exception:  # noqa: BLE001 - keep the last one known
                titles = []
            if titles:
                self.target_title = titles[0]
        return self.target_title

    @property
    def dry_run(self) -> bool:
        """Dry-run mode: actions are decided and reported, none is carried out (ActionRunner.mode)."""
        return getattr(self.runner, "mode", "drive") == "dry_run"

    @property
    def background_only(self) -> bool:
        """Background mode: nothing takes the real cursor, the keyboard or the front window."""
        return getattr(self.runner, "mode", "drive") == "background"

    def end_dry_run(self, what: str) -> None:
        """A dry run ends at its first decision: the screen never changes, so there is nothing more to decide."""
        self._end_task(f"🧪 dry run: {what}; nothing was carried out")

    def check_covered(self) -> None:
        """Before working in the target app: a fully covered Chrome window shows stale pixels and builds no page
        tree, so bring it forward (once per task) or warn, as settings.uncover_target says."""
        if self.uncover is not None and self.target_pid is not None:
            self.uncover.check(self.target_pid, self._last_app, may_raise=not self.background_only,
                               window=self.working.number_for(self.target_pid))

    def _give_up(self, reason: str) -> None:
        """The last rung: stop, and say plainly what it is stuck on, why it stopped and what it tried."""
        message = self.skills.stuck_message(reason)
        self.say(message)
        self._end_task(f"🛑 {message}")


    def _retarget(self, action: Action) -> None:
        """After opening an app or a URL, that app becomes the one Wingman works in (and it says so). With a desktop,
        by the same rules as at the start (place.py): another app it opened gets a place of the task's own there (its
        main window, a new document or window), never one of his windows; a web address is worked on in the new tab
        it opened, once that tab is seen. What was there before the action was taken by the guard (_before_open)."""
        was, before, self._before_open = self.target_pid, self._before_open, None
        if action.kind == "open_app" and action.app:
            pid = self._pid_for_app(action.app)
            if pid is not None:
                self.target_pid = pid
            if self.desktop is not None and pid is not None and pid != was:
                back = self._made_window_in(pid)
                if back is not None:  # back to the window it made there (its page still loaded), never a new one
                    self._resolved_number = back
                    self._announce_target("back to its own window", opened=True)
                    self.log(f"   (back in my own {action.app} window)")
                    return
                launched = (before or {}).get("running") is not None and action.app.lower() not in before["running"]
                if launched:  # the windows it shows at launch, not after an action of the task's: his
                    self.working.start_windows[pid] = self._windows_appearing(pid, self.clock() + 10.0)
                self._withhold_window(pid)
                self._own_place_in(pid, making=self._meant is not None and self._meant.creates)
                return
        elif action.kind == "open_url":
            # the process and window seen showing the page (browsers.open_in); never a guess from the app's name
            opened = self._url_opened()
            if self.desktop is not None:  # the browser that opened it, never whichever app is in front
                pid = opened.receiver if opened is not None else None
                browsers = (before or {}).get("browsers")
                if pid in (None, self.runner.host_pid, os.getpid()) or not self._is_browser(pid) or browsers is None:
                    self._withhold_window(self.target_pid)  # no tab can be told for the task's
                    self._find_new_place(None, {}, "not known")
                    return
                ww = self.working
                if ww.pid == pid and ww.number is not None and not ww.withheld:  # a window of the task's there
                    self._follow_page(opened, browsers.get(pid) or {}, "ok")
                    return
                if pid in browsers:  # running, and no window of the task's in it: the page is in one of his
                    self._follow_page(opened, {}, "ok")
                    return
                self.target_pid = pid  # launched by the address: a lone new tab in a lone window is the task's
                self._withhold_window(pid)
                self._find_new_place(pid, {}, "ok", launched=True, opened=opened)
                return
            pid = opened.receiver if opened is not None else None
            if pid is None or pid in (self.runner.host_pid, os.getpid()):
                how = opened.method if opened is not None and pid is None else ""  # handed to another app
                self.log(f"   ({how or f'no new window could be seen showing {action.url}'}: still working in "
                         f"{self._app_name()})")
                return
            self.target_pid = pid
        if action.kind in ("open_app", "open_url") and (self.target_pid != was or action.kind == "open_url"):
            self._announce_target("opened")
        if action.kind == "open_url":
            self.work_in_opened(opened.number, opened.window)

    def _made_window_in(self, pid: int) -> int | None:
        """A window the task made in app `pid` that is still open (one where its page loaded first), else None."""
        ww = self.working
        try:
            open_now = [w.number for w in self.desktop.windows(pid) if w.on_screen and w.number in ww.made]
        except Exception:  # noqa: BLE001 - not known: a new place, as before
            return None
        return next((n for n in open_now if n in ww.loaded), open_now[0] if open_now else None)

    def _url_opened(self):
        """open_url's outcome just now (executor.Opened: the process and window that showed the page), or None."""
        last = getattr(self.runner, "last", None)
        return last[2] if last and hasattr(last[2], "receiver") else None

    def work_in_opened(self, number: int | None, title: str) -> None:
        """The task works in the window open_url's page appeared in (executor.Opened: the new window, or the one with
        the new tab), not whichever window of that app has focus: it becomes the working window (a tab or window the
        task's own action opened is the task's; the other tabs there stay his, R5), and so the task window for real
        input (_sync_task_window). With a desktop the new tab is found by identity first (place._find_new_place),
        which calls this when it cannot tell it apart."""
        if title and title != self.target_title:
            self.target_title = title
            self.log(f"🎯 working in the new tab: {title}")
        if number is None:
            return
        self._resolved_number, self._resolved_title = number, title or None
        self._pin_working("the page it opened")
        self.working.loaded.add(number)  # its own page shows there (D7)
        self.working.page_loaded(number)
        if self.desktop is not None:
            self.target_title = self.working.title or self.target_title



    def _resolve_target(self, request: str) -> None:
        """Hold a task to the window its request names: a quoted window or page title is looked for among that
        app's windows in every process of that name (a second Chrome is common in tests), raised if it is not in
        front, and refused if it is nowhere. A named app is used even when another one is in front."""
        if self.windows is None:
            return
        running = [(n, p) for n, p in self.windows.running() if p not in (self.runner.host_pid, os.getpid())]
        app = _named_app(request, [n for n, _ in running])
        title = _quoted_title(request)
        same = [p for n, p in running if app and n.lower() == app.lower()]
        if not title:
            if same and self.target_pid not in same:
                self.target_pid = same[0]
            return
        candidates = [(n, p) for n, p in running if not app or n.lower() == app.lower()]
        seen, matches = 0, []
        for name, pid in candidates:
            titles = self.windows.titles(pid)
            seen += len(titles)
            hit = next((t for t in titles if title.lower() in t.lower()), None)
            if hit is not None:
                matches.append((pid, hit))
        if len(same) > 1:
            self.log(f"   ({len(same)} {app} processes are running; using the one with a window titled \"{title}\")")
        if not matches:
            if not seen:  # no window could be read at all: nothing to check against
                self.log('   (could not read any window titles; working in the app in front)')
                return
            self._refusal = f'I cannot find a window titled "{title}"'  # nothing of his window is named
            return
        pid, hit = next((m for m in matches if m[0] == self.target_pid), matches[0])
        front_pid = self._frontmost()[1]
        self.target_pid = pid
        self._resolved_title, self._resolved_number = hit, self._number_titled(pid, hit)  # pinned when announced
        if front_pid != pid or self.windows.titles(pid)[:1] != [hit]:
            self.target_title = hit
            if self.background_only:  # it works in that window where it is, through the background lane
                self.log(f'   (Background mode: not bringing "{hit}" forward)')
                return
            if self.foreground is not None:
                self.foreground.before_foreground("raise", "window")
            self.windows.raise_window(pid, title)

    def _number_titled(self, pid: int, title: str) -> int | None:
        """The number of app `pid`'s one window with this Accessibility title (Quartz has "Page" for "Page - Google
        Chrome"); with several, the focused one if it is among them; else None (it cannot be told)."""
        if self.desktop is None:
            return None
        from wingman.live.engine_parts import _window_name

        try:
            hits = [w.number for w in self.desktop.windows(pid) if w.title.strip() in (title.strip(),
                                                                                       _window_name(title))]
            focused = self.desktop.focused(pid) if len(hits) > 1 else None
        except Exception:  # noqa: BLE001
            return None
        if len(hits) > 1 and focused not in hits:
            self.log(f'   ({len(hits)} windows are titled "{title}": working in the one in front)')
        return hits[0] if len(hits) == 1 else focused if focused in hits else None

    def protect_user_pages(self) -> None:
        """A task is setting itself up: remember the target app's windows as they are now (the user's own pages), so
        nothing it does lands on them (_guard). With a desktop, by window number and the tabs it has opened so far;
        else by title."""
        pid = self.target_pid
        if pid is None:
            self._user_pages = None
            return
        if self.desktop is not None:
            try:
                numbers = {w.number for w in self.desktop.windows(pid)}
            except Exception:  # noqa: BLE001
                numbers = set()
            self._user_pages = (pid, numbers, self._tabs_opened.get(pid, 0))
            return
        titles = set(self.windows.titles(pid)) if self.windows is not None else set()
        self._user_pages = (pid, titles, None)

    def _user_page_in_front(self, pid: int | None = None) -> bool:
        """The target app's front window is still one of the user's own pages (as it was when the setup began): with
        a desktop, its focused window is one of the windows then and no tab or window was opened since (never told
        by a title alone); else its front window's title is one of the titles then."""
        if self._user_pages is None:
            return False
        own_pid, known, opened = self._user_pages
        pid = self.target_pid if pid is None else pid
        if pid != own_pid or not known:
            return False
        if opened is not None:
            if self._tabs_opened.get(pid, 0) > opened:
                return False
            try:
                return self.desktop.focused(pid) in known
            except Exception:  # noqa: BLE001 - cannot tell: taken as his
                return True
        return self.windows is not None and self.windows.titles(pid)[:1] in [[t] for t in known]

    def after_setup(self) -> None:
        """The setup was confirmed: work where it left the screen. The app is the one its last open_app / open_url
        moved to (else the same one), the window that app's front window now (the new tab or window); say so."""
        if not self._announce_target("where the setup left it"):  # the window in front is one of his
            self._ask_for_a_window(f"The {self._app_name() or 'app'} window in front is one of yours, so I am not "
                                   "working in it. Open the page there in a new tab and say resume.", "which window")

    def _guard(self, action: Action, target: Element | None, obs: Observation) -> str:
        """Why an action must not run, or "": for every task, nothing goes to his other windows or the tabs he had
        open (_guard_pages). And while a task that had to set itself up is under way, nothing goes to the user's own
        page in a browser: with that page in front only a new tab or window may be opened (open_url, open_app, cmd+t
        / cmd+n, the browser's own buttons); typing (the address bar too), clicks, scrolls and keys on it are
        refused."""
        self._windows_appeared()  # a window its last action opened is known before this one runs
        why = self._guard_pages(action, target, obs)  # every task, both brains: his other windows and tabs
        if why:
            self.log(f"🛡  not done: {why}")
            self.record_event({"event": "refused", "action": action.describe(), "why": why})
            return why
        if action.kind == "open_url" and (why := self._window_for_url(action, obs)):
            self.log(f"🛡  not done: {why}")
            return why
        if action.kind in ("open_app", "open_url"):  # what was there before it, for _retarget
            self._before_open = self._before_action(action)
        if self._user_pages is None or self.skills.task is None or obs.page is None or obs.pid != self._user_pages[0]:
            return ""
        content = obs.content if obs.content is not None else len(obs.elements)
        index = next((i for i, e in enumerate(obs.elements) if target is not None and e.id == target.id), None)
        chrome = target if index is not None and index >= content else None  # the browser's own UI, not the page
        if self._user_page_in_front(obs.pid):
            opens = action.kind in ("open_url", "open_app", "wait") or (
                action.kind == "key" and (action.keys or "").replace(" ", "").lower() in NEW_TAB_KEYS)
            browser_button = (chrome is not None and action.kind in POINTER_KINDS
                              and chrome.role not in TEXT_INPUT_ROLES)
            if not (opens or browser_button):
                bar = " (its address bar)" if chrome is not None and chrome.role in TEXT_INPUT_ROLES else ""
                # the instruction first: the brain's history shows only the start of a long line; his page's
                # title is not given (it would reach the prompt and the run log)
                why = f'open a new tab first (key "cmd+t", or open_url): that is the user\'s own page{bar}'

        if why:
            self.log(f"🛡  not done: {why}")
            self.record_event({"event": "refused", "action": action.describe(), "why": why})
        return why

    def _announce_target(self, why: str = "start", opened: bool = False, consented: bool = False,
                         pointed: bool = False) -> bool:
        """Say which app and window the task works in: the log, the status, the run log, the score and the event
        stream (events.Target). With a desktop the window is the one pinned (_pin_working); while none is settled
        (withheld) only the app is said: no title of a window of his is written anywhere. False: withheld."""
        name, resolved = "", self._resolved_title
        if self.windows is not None:
            name = next((n for n, p in self.windows.running() if p == self.target_pid), "")
            if self.desktop is None:
                titles = self.windows.titles(self.target_pid) if self.target_pid else []
                self.target_title = resolved or (titles[0] if titles else "")  # the window its request named, else front
        pinned_ok = True
        if self.desktop is not None and self.working.withheld and self._resolved_number is None and not consented:
            pinned_ok = False  # nothing settled yet (its own place is being made): only the app is said
        else:
            pinned_ok = self._pin_working(why, opened, consented, pointed)
        if self.desktop is not None:
            self.target_title = self.working.title if pinned_ok else ""
        pinned = self._working_title_now()
        if pinned and pinned != _window_name(self.target_title):
            self.target_title = pinned
        name = name or self._frontmost()[0]
        where = f"{name}: {self.target_title}" if self.target_title else name
        self.log(f"🎯 working in {where}")
        self._status("watching", f"working in {where}")
        self.record_event({"event": "target", "app": name, "title": self.target_title, "pid": self.target_pid})
        self.events(ev.Target(app=name, window=self.target_title, pid=self.target_pid, why=why))
        self.skills.set_target(where, name)
        return pinned_ok

    def _app_name(self) -> str:
        """The target app's name: from the window list, else the app last read, else the app in front."""
        if self.windows is not None and self.target_pid is not None:
            try:
                name = next((n for n, p in self.windows.running() if p == self.target_pid), "")
            except Exception:  # noqa: BLE001
                name = ""
            if name:
                return name
        return self._last_app or self._frontmost()[0] or ""

    def _reestablish_target(self, why: str, consented: bool = False) -> None:
        """After a take-over or a pause, the task keeps its window: its title is read again (a tab may have
        navigated meanwhile) and the target is published again with the reason. Nothing is raised or switched. If
        that window is gone (closed, minimised), the app's window in front now is pinned only if the task may use it
        (one it opened, or consented: he was asked and said resume to work in the window in front); a window of his
        is never pinned by itself: it says so and waits."""
        self._forget_click()  # a site change seen from now on may be yours, not its last click's
        self._window_asked = False
        ww = self.working
        if ww.number is not None and not ww.withheld and not self._working_gone():
            self._resolved_number = ww.number  # its window is still there: kept
        if not self._pin_working(why, consented=consented):  # else the window in front now, if it may use it
            self.target_title = ""
            app = self._app_name() or "the app"
            self._ask_for_a_window(f"The {app} window in front is one of yours, so I am not working in it. Bring "
                                   "back my window, or say resume to work in the window in front.", "which window")
            return
        self.current_title()
        self.events(ev.Target(app=self._app_name(), window=self.target_title, pid=self.target_pid, why=why))

    def _forget_click(self) -> None:
        forget = getattr(self.runner, "forget_click", None)
        if forget is not None:
            forget()

    def _failure(self, what: str, e: Exception) -> None:
        """A model call, a capture or a read failed. A failure that looks passing (no connection, a server that went
        away or is loading) is retried with backoff (1, 2, 4 s), after waiting for a local model server to come
        back; past settings.failure_retries a long task pauses with a plain message (resume carries on) and any
        other task ends as before."""
        from wingman.live.spend import CapReached

        if isinstance(e, CapReached):  # no hosted call was started: a hard cap, not a failure to retry
            if self.task_active:
                self._spend_pause(str(e))
            else:
                self._say_spend(str(e))
            return
        self._fail_streak += 1
        if self.task_active:  # mid-task: the panel hears of it too (the log keeps the line once)
            self.events(ev.Notice(what="model_error", line=f"{what} failed ({self._fail_streak}× in a row): {e}"))
        self.detail(f"⚠️  {what} failed ({self._fail_streak}× in a row): {e}")
        if not self.task_active:
            self.log(f"❌ {what} failed: {plain(str(e), 160)}")
            return
        ongoing = self.skills.task.ongoing if self.skills.task is not None else None
        passing = bool(PASSING_FAILURE.search(str(e)))
        if (passing or ongoing is not None) and self._fail_streak <= self.s.failure_retries:
            if not (passing and self._wait_for_model_server()):
                self._sleep_unless_stopped(min(2.0 ** (self._fail_streak - 1), 8.0))
            self._want_full = self.task_active and not self.control.killed.is_set()
            return
        if ongoing is not None:
            said = (f"{what[:1].upper() + what[1:]} keeps failing ({plain(str(e), 120)}). Paused: press Resume, or "
                    "say resume, to carry on.")
            self.log(f"⏸  {said}")
            self._status("paused", f"{what} keeps failing")
            self.record_event({"event": "paused", "why": "failure", "what": what, "error": str(e)[:300]})
            self.control.paused.set()
            self._paused_announced = True
            self._pause_began("failure")
            self.save_shot("failure")
            ongoing.save(force=True)
            return
        said = f"brain error: {e}" if what == "the model" else f"{what} failed: {e}"
        self.log(f"❌ {said}")
        self._status("error", str(e))
        self._end_task(f"🛑 {said}", announced=True)

    def _sleep_unless_stopped(self, seconds: float) -> None:
        deadline = self.clock() + seconds
        while self.clock() < deadline and not self.control.killed.is_set() and not self.cancel.is_set():
            self.sleep(min(0.2, max(deadline - self.clock(), 0.001)))

    def _wait_for_model_server(self) -> bool:
        """The local model server stopped answering (restarted, or still loading the model): wait until it answers
        again, up to settings.model_wait_seconds. True if it came back (False: not a local server, or it did not)."""
        profile = getattr(self.brain, "profile", None)
        base = getattr(profile, "base_url", "") or ""
        if getattr(profile, "provider", "") != "ollama" or not any(h in base for h in ("localhost", "127.0.0.1")):
            return False
        self.notice("model_server", f"⏳ The local model server is not answering; waiting for it (up to "
                    f"{self.s.model_wait_seconds:.0f} s)")
        self._status("paused", "waiting for the local model server")
        deadline = self.clock() + self.s.model_wait_seconds
        while self.clock() < deadline and not self.control.killed.is_set():
            if self.model_server_up(base):
                self.notice("model_server", "▶️  The local model server answers again; carrying on")
                self.record_event({"event": "model_server", "back": True})
                return True
            self._sleep_unless_stopped(2.0)
        self.record_event({"event": "model_server", "back": False})
        return False

    def model_server_up(self, base: str) -> bool:
        """Ollama answers /api/version (a seam for tests)."""
        try:
            from wingman import net

            return net.get(base.rstrip("/") + "/api/version", timeout=2.0).status_code == 200
        except Exception:  # noqa: BLE001
            return False

    def _pause_began(self, why: str = "you") -> None:
        self._paused_at, self._pause_why = self.clock(), why
        ongoing = self.skills.task.ongoing if self.skills.task is not None else None
        if ongoing is not None:
            ongoing.paused()

    def _took_over_note(self) -> str:
        """" (you took over for 40 s)": how long the pause lasted, told to the brain and kept for the checkpoint."""
        if self._paused_at is None:
            return ""
        secs, self._paused_at = self.clock() - self._paused_at, None
        if secs < 1:
            return ""
        if getattr(self, "_pause_why", "you") != "you":
            return f" (after a pause of {secs:.0f} s)"
        note = f"you took over for {secs:.0f} s"
        self.events(ev.Notice(what="took_over", line=f"You took over for {secs:.0f} s"))
        self.recent.append(f"(the user took over for {secs:.0f} s; the screen may have changed: look before acting)")
        self.record_event({"event": "took_over", "seconds": round(secs, 1)})
        ongoing = self.skills.task.ongoing if self.skills.task is not None else None
        if ongoing is not None:
            ongoing.took_over += secs
        return f" ({note})"

    def _is_ongoing(self) -> bool:
        task = self.skills.task
        return task is not None and task.ongoing is not None

    def _no_finish(self) -> bool:
        """This task has no finish (live/ongoing.py): a "complete" or "done" is not the end, and the brain hears so."""
        task = self.skills.task
        if task is None or task.ongoing is None:
            return False
        note = "(this task has no finish: it goes on until the user stops it; keep going and get better at it)"
        if not self.recent or self.recent[-1] != note:
            self.recent.append(note)
        return True

    def resume_saved(self, state: dict) -> None:
        """Carry on with a long task saved before a crash or a restart (<home>/ongoing.json)."""
        goal = str(state.get("goal") or "")
        self._resume_saved = state
        self.log(f"▶️  resuming the long task: {goal}")
        self.typed.append(goal)
        self._new_instruction(goal)
        self._instant_text = None
        task = self.skills._task()
        task.triaged, task.triage_by = True, "resume"
        task.kinds[task.goal] = "steps"
        self.skills.start_ongoing(float(state.get("minutes") or 0.0), saved=state)
        app = state.get("app") or ""
        pid = None
        if app and self.windows is not None:
            pid = next((p for n, p in self.windows.running() if n == app), None)
        if self.desktop is not None:
            self._resume_place(pid, state)
        elif pid is not None and pid != self.target_pid:
            self.target_pid = pid
            self._announce_target("resumed", consented=True)  # he resumed it: where it left off
        self._resume_saved = None

    def _resume_place(self, pid: int | None, state: dict) -> None:
        """A resumed long task works in the window it had, never a new place of its own: the saved window number if
        that window is still open with the saved title; else it asks (nothing of a window of his is read meanwhile;
        a title alone, "Untitled" or "New Tab", cannot tell a window apart, R6)."""
        from wingman.live.engine_parts import _window_name

        title = _window_name(str(state.get("title") or ""))
        number = state.get("window")
        try:
            windows = self.desktop.windows(pid) if pid is not None else []
        except Exception:  # noqa: BLE001 - cannot tell: it asks
            windows = []
        same = [w for w in windows if title and _window_name(w.title) == title]
        found = next((w.number for w in same if w.number == number), None)  # never by title alone (R6)
        if found is not None:
            self.target_pid = pid
            self._resolved_number = found
            self._announce_target("resumed where it left off")
            return
        if pid is not None:
            self.target_pid = pid
        self._withhold_window(self.target_pid)
        app = str(state.get("app") or "") or "app's"
        where = f"the {app} window “{title}”" if title else f"the {app} window it worked in"
        self._ask_for_a_window(f"I could not find {where} to carry on the long task there. Bring it to the front and "
                               "say resume, or say which window to use.", "which window")

    def compact_history(self, summary: str, keep: int) -> None:
        """The task's step history down to a summary line and its last `keep` lines (a long task's checkpoint), so
        the prompt and the session's memory do not grow with the length of the session."""
        task = self.skills.task
        start = task.recent_start if task is not None else 0
        body = self.recent[start:]
        if len(body) <= keep + 1:
            return
        removed = len(body) - keep - 1
        self.recent = self.recent[:start] + [summary] + body[-keep:]
        self._guard_from = max(start, self._guard_from - removed)
        if task is not None and task.setup_end > start:
            task.setup_end = max(start, task.setup_end - removed)

    def _bound_memory(self) -> None:
        """Caps on what the session keeps between passes: the action history, the requests, the futile-action and
        dead-scroll records."""
        if len(self.recent) > RECENT_CAP:
            drop = len(self.recent) - RECENT_KEEP
            self.recent = self.recent[drop:]
            self._guard_from = max(0, self._guard_from - drop)
            task = self.skills.task
            if task is not None:
                task.recent_start = max(0, task.recent_start - drop)
                task.setup_end = max(0, task.setup_end - drop)
        del self.requests[:-REQUESTS_CAP]
        if len(self._futile) > 200:
            self._futile = {}
        if len(self._dead_scrolls) > 100:
            self._dead_scrolls = set()

    def rotate_logs(self, segment: int) -> None:
        """A long task's run.jsonl and agent.log start afresh at each checkpoint; the first segment (the task's
        start) and the newest settings.keep_segments are kept."""
        if self.run_dir is None or self.pinned_log:
            return
        for name, stem, ext in (("run.jsonl", "run", ".jsonl"), ("agent.log", "agent", ".log")):
            cur = self.run_dir / name
            try:
                if cur.exists() and cur.stat().st_size > 0:
                    cur.rename(self.run_dir / f"{stem}.{segment:03d}{ext}")
                old = sorted(self.run_dir.glob(f"{stem}.[0-9][0-9][0-9]{ext}"))
                for path in old[1:max(1, len(old) - self.s.keep_segments)]:  # the first stays, and the newest
                    path.unlink()
            except OSError as e:
                self.detail(f"(could not rotate {name}: {e})")

    def save_shot(self, kind: str) -> None:
        """A screenshot of the window for a checkpoint or a failure, in the run folder (the newest keep_shots)."""
        if self.run_dir is None or self.target_pid is None or self.pinned_log:
            return
        try:
            shot = self._grab_window(self.target_pid)
            if shot is None:
                return
            folder = self.run_dir / "shots"
            folder.mkdir(exist_ok=True)
            img = resize_to_width(shot[0], 1024).convert("RGB")
            img.save(folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{kind}.jpg", quality=70)
            for old in sorted(folder.glob("*.jpg"))[:-max(self.s.keep_shots, 1)]:
                old.unlink()
        except Exception as e:  # noqa: BLE001 - a screenshot is best-effort
            self.detail(f"(no {kind} screenshot: {e})")

    def _frontmost(self) -> tuple[str, int | None]:
        from wingman.perception import frontmost_app

        return frontmost_app()

    def _pid_for_app(self, name: str) -> int | None:
        from wingman.perception import pid_for_app

        return pid_for_app(name)

    def _grab_window(self, pid: int):
        """The app's window (image, (x, y, w, h)): the working window by its number when it is pinned (None when it
        is not on screen). With a desktop and nothing pinned for that app, or while it is withheld: None (never the
        app's front window, which may be his). Without a desktop, the app's front window."""
        number = self.working.number_for(pid)
        if self.desktop is not None:
            if number is None or self.working.withheld:
                return None
            return self.desktop.capture(pid, number)
        from wingman.live.screen_stream import grab_app_window

        return grab_app_window(pid)

    def _consume_inputs(self) -> None:
        if self.typed:
            self.requests.extend(self.typed)
            self.typed = []

    def _interrupted(self) -> bool:
        return self.cancel.is_set() or self.control.killed.is_set() or self.control.paused.is_set()

    def _end_task(self, message: str, speak: bool = True, announced: bool = False) -> None:
        """The one way a task ends, whatever ended it: its line, one TaskEnd, and everything let go (keys, the last
        click, keeping awake), learning and the attempts file. Once only: a task already ended is not ended again (a
        stop with no task is still said, and lets go of any key). announced: its line and status were given already
        (a failure). Ended during the loop's work (in an action, a model call, a skill), the task stops at once and
        lets go of keys at once; its TaskEnd, run-log record and learning wait until that work has unwound
        (_settle_end), so TaskEnd is the last event of the task: no ActionEnd, Call or look record after it."""
        if not self.task_active:
            if message.startswith("stopped"):
                self.log(message)
                self._status("stopped", message)
                self.runner.release_keys()
            return
        self.task_active = False  # first: whatever this calls back into sees an ended task
        ww = self.working
        if self._goal and ww.active:  # G5f: a follow-up soon after keeps this window (or this decision)
            number = None if ww.withheld else ww.number
            self._previous_place = {"request": self._place_request or self._goal, "pid": ww.pid, "number": number,
                                    "made": number is not None and number in ww.made | ww.appeared,
                                    "ended": self.clock(), "meant": getattr(self, "_meant", None)}
        ww.active = False
        self._place_asked = self._use_it = None
        if not announced:
            head = next((m for m in ("✅ ", "🛑 ", "💬 ", "🧪 ") if message.startswith(m)), "")
            shown = head + plain(message[len(head):], 200)
            self.log(shown)  # plain words; the whole message (the checker's evidence) is in agent.log and run.jsonl
            if shown != message:
                self.detail(message)
            if speak and message.startswith("✅"):
                self.say(message.removeprefix("✅").strip())  # "done", in one line (a no-op unless speech is on)
            self._status("done" if message.startswith("✅") else "stopped", message.lstrip("✅🛑 "))
        self._want_full = False
        self._user_pages = None
        self.text.plan = ""
        self.typed = []
        self.runner.release_keys()
        self._forget_click()
        self._sync_task_window()  # the task ended: no window is the task's
        forget = getattr(getattr(self.runner, "executor", None), "forget_task", None)
        if callable(forget):
            forget()  # the browser its pages went to belongs to this task only
        if self.keep_awake is not None:
            self.keep_awake.release()
        self._paused_at = None
        self._ending = message
        if not self._working:
            self._settle_end()

    def _settle_end(self) -> None:
        """The ended task's TaskEnd and task_end record, then its score and learning (skills.finish) and attempts
        file: right away, or once the loop's work in which it ended has unwound."""
        message, self._ending = self._ending, None
        then, self._then = self._then, []  # this task's, taken first: never left for the next task to run
        if message is None:
            return
        spent = self._task_spend_ended()  # its hosted spend by role and model, and the day's total
        self.events(ev.TaskEnd(outcome=_outcome(message), result=_result_text(message), cost=spent["cost"],
                               spend=tuple(spent["by"]), day_cost=spent["day"]))
        self.record_event({"event": "task_end", "success": message.startswith("✅"), "message": message,
                           "cost": spent["cost"], "spend": spent["by"], "day_cost": spent["day"]})
        self.skills.finish(message.startswith("✅"), message)
        if self.run_dir is not None and not self.pinned_log:
            write_attempts(self.run_dir)
        for fn in then:
            fn()
        self.skills.learner.submit("releasing models", self._release_models)  # after the task's learning

    def after_task_end(self, fn) -> None:
        """Run `fn` once the ended task's end has been settled (its run counted by skills.finish): at once if it has."""
        if self._ending is None:
            fn()
        else:
            self._then.append(fn)

    def _interrupt_reason(self) -> str:
        if self.control.killed.is_set():
            return "Esc Esc"
        if self.control.paused.is_set():
            return "you clicked or typed (taking over)"
        return "you started speaking"

    def _what_it_sees(self, obs: Observation) -> str:
        """For a question it could not answer by reading: what the page is, in its own words (in a browser, the
        page's texts, not its toolbar's "Back"; "Forward")."""
        shown = obs.elements if obs.page is None else obs.elements[:obs.content] if obs.page and obs.content else []
        texts = [" ".join(t.split())[:60] for e in shown for t in (e.label, e.value) if t and t.strip()][:4]
        where = f' "{self.target_title}"' if self.target_title else ""
        shows = "; ".join(f'"{t}"' for t in texts) or "nothing readable"
        return (f"I could not find that by reading this page{where} and would have to keep using your cursor; "
                f"it shows: {shows}")
