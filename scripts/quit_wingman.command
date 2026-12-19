#!/bin/bash
# Finder fallback for a hidden status item. Never launch the app just to quit it.
set -eu
cd "$(dirname "$0")/.."
exec .venv/bin/python - <<'PY'
from pathlib import Path
from AppKit import NSRunningApplication
from Foundation import NSDate, NSRunLoop

bundle = Path.home() / "Applications/Wingman.app"
apps = [a for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_("local.khang.wingman")
        if a.bundleURL() and Path(a.bundleURL().path()) == bundle]
if not apps:
    print("Wingman is already closed.")
for app in apps:
    app.terminate()
    for _ in range(50):
        if app.isTerminated():
            print("Wingman closed.")
            break
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(.1))
    else:
        raise SystemExit(f"Wingman is still running. Check process {app.processIdentifier()} in Activity Monitor.")
PY
