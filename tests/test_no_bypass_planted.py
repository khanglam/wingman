"""The independent review's 16 planted bypasses (r11): calls that reach an app without ActionRunner.run. Each
planted line acts on an app; the no-bypass scan (tests/test_no_bypass.py) must find every one."""

import pytest

import test_no_bypass as scan

PLANTED = {
    "quartz_attr": "import Quartz\ndef f(ev):\n    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)\n",
    "quartz_pid": "import Quartz\ndef f(ev):\n    Quartz.CGEventPostToPid(9, ev)\n",
    "ax_module_attr": "import ApplicationServices as A\ndef f(el):\n    A.AXUIElementPerformAction(el, 'AXPress')\n",
    "ax_set_attr": "import ApplicationServices as A\ndef f(el):\n    A.AXUIElementSetAttributeValue(el, 'AXValue', 'x')\n",
    "driver_run": "def f(sess, t):\n    sess.runner.executor.driver.run('key', t, keys='cmd+w')\n",
    "runner_private": "def f(runner, a):\n    runner._execute(a, None, None, 9)\n",
    "bound_alias": "def f(ex):\n    press = ex.key_down\n    press('a', pid=9)\n",
    "partial": "import functools\ndef f(ex):\n    functools.partial(ex.key_down, 'a')()\n",
    "methodcaller": "import operator\ndef f(ex):\n    operator.methodcaller('key_down', 'a')(ex)\n",
    "getattribute": "def f(ex):\n    ex.__getattribute__('key_down')('a')\n",
    "lambda_alias": "def f(ex):\n    go = lambda: ex.key_down('a')\n    return go\n",
    "osascript": "import subprocess\ndef f():\n    subprocess.run(['osascript', '-e', 'tell application \"System Events\" to "
                 "keystroke \"w\" using command down'])\n",
    "nsapplescript": "from Foundation import NSAppleScript\ndef f(src):\n    NSAppleScript.alloc().initWithSource_(src)"
                     ".executeAndReturnError_(None)\n",
    "apple_event_url": "def f(browsers, pid):\n    browsers.send(pid, 'https://example.com/delete?id=1')\n",
    "nsworkspace_open": "from AppKit import NSWorkspace\ndef f(url):\n    NSWorkspace.sharedWorkspace().openURL_(url)\n",
    "backend_b": "def f(driver, t):\n    driver.b.key_target(t)\n",
    "nsapplescript_attr": "import Foundation\ndef f(src):\n    Foundation.NSAppleScript.alloc().initWithSource_(src)\n",
}


@pytest.mark.parametrize("name", sorted(PLANTED))
def test_the_scan_finds_a_planted_action(tmp_path, monkeypatch, name):
    pkg = tmp_path / "wingman"
    (pkg / "live").mkdir(parents=True)
    (pkg / "live" / "sneaky.py").write_text(PLANTED[name])
    monkeypatch.setattr(scan, "SRC", pkg)
    found = list(scan._calls())
    assert found, f"the scan misses: {PLANTED[name]!r}"
