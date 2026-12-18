"""Wingman's windows ignore the mouse for exactly the agent's own real-cursor actions: on just before the input, off
after it, also when it raises. Background-lane work never switches them. Fakes only: FakeDriver brackets a
foreground action the way lanes.Driver's set_foreground_hooks contract says."""

import pytest

from wingman.live.click_through import ClickThrough


class FakeDriver:
    def __init__(self, events):
        self.events, self.enter, self.exit = events, lambda: None, lambda: None

    def set_foreground_hooks(self, enter, exit):
        self.enter, self.exit = enter, exit

    def run(self, foreground=True, fail=False):
        if not foreground:
            self.events.append("background click")
            return "ok"
        self.enter()
        try:
            self.events.append("click")
            if fail:
                raise RuntimeError("could not click")
            return "ok"
        finally:
            self.exit()


def wired():
    events: list[str] = []
    guard = ClickThrough(lambda on: events.append("on" if on else "off"))
    driver = FakeDriver(events)
    driver.set_foreground_hooks(guard.engage, guard.release)
    return driver, events, guard


def test_on_then_the_click_then_off():
    driver, events, guard = wired()
    assert driver.run() == "ok" and driver.run() == "ok"
    assert events == ["on", "click", "off", "on", "click", "off"] and not guard.on


def test_off_even_when_the_action_raises():
    driver, events, guard = wired()
    with pytest.raises(RuntimeError):
        driver.run(fail=True)
    assert events == ["on", "click", "off"] and not guard.on


def test_background_lane_work_never_switches_the_windows():
    driver, events, _ = wired()
    driver.run(foreground=False)
    assert events == ["background click"]


def test_a_nested_enter_switches_once():
    events: list[str] = []
    guard = ClickThrough(lambda on: events.append(on))
    guard.engage()
    guard.engage()
    guard.release()
    guard.release()
    assert events == [True, False]
