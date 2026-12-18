"""Keep the Mac awake while a task runs, and only then.

An IOKit power assertion (IOPMAssertionCreateWithName, "PreventUserIdleDisplaySleep": the display stays on, which
also keeps the system awake; a sleeping display would give black screenshots) is taken when a task starts and
released when it ends. macOS releases a process's assertions when the process exits, however it exits, so a crash
cannot leave one behind; quitting releases it explicitly too. Without IOKit (not macOS), `caffeinate -d -i -w <our
pid>` is started instead, which exits with this process. Both show in `pmset -g assertions` under the reason below.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import subprocess
import threading
from typing import Callable

REASON = "Wingman is working on a task"
ASSERTION = "PreventUserIdleDisplaySleep"
K_CF_STRING_ENCODING_UTF8 = 0x08000100
K_IOPM_ASSERTION_LEVEL_ON = 255


class _IOKit:
    """The three calls needed, through ctypes (no extra dependency)."""

    def __init__(self):
        iokit = ctypes.cdll.LoadLibrary(ctypes.util.find_library("IOKit"))
        cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation"))
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        iokit.IOPMAssertionCreateWithName.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                                      ctypes.POINTER(ctypes.c_uint32)]
        iokit.IOPMAssertionCreateWithName.restype = ctypes.c_int
        iokit.IOPMAssertionRelease.argtypes = [ctypes.c_uint32]
        iokit.IOPMAssertionRelease.restype = ctypes.c_int
        self.iokit, self.cf = iokit, cf

    def _cfstr(self, text: str):
        return self.cf.CFStringCreateWithCString(None, text.encode(), K_CF_STRING_ENCODING_UTF8)

    def create(self, kind: str, reason: str) -> int | None:
        k, r = self._cfstr(kind), self._cfstr(reason)
        aid = ctypes.c_uint32(0)
        try:
            ok = self.iokit.IOPMAssertionCreateWithName(k, K_IOPM_ASSERTION_LEVEL_ON, r, ctypes.byref(aid)) == 0
        finally:
            self.cf.CFRelease(k)
            self.cf.CFRelease(r)
        return aid.value if ok else None

    def release(self, aid: int) -> bool:
        return self.iokit.IOPMAssertionRelease(aid) == 0


def _caffeinate(argv: list[str]):
    return subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class KeepAwake:
    """hold() when a task starts, release() when it ends (both idempotent). `backend` and `spawn` are seams for
    tests."""

    def __init__(self, backend=None, spawn: Callable | None = None, log: Callable[[str], None] = lambda _: None):
        self._backend = backend
        self._spawn = spawn or (lambda argv: _caffeinate(argv))  # looked up when called (tests replace it)
        self.log = log
        self._lock = threading.Lock()
        self.assertion: int | None = None
        self.process = None

    @property
    def held(self) -> bool:
        return self.assertion is not None or self.process is not None

    def hold(self) -> bool:
        with self._lock:
            if self.held:
                return True
            try:
                backend = self._backend or _IOKit()
                self._backend = backend
                self.assertion = backend.create(ASSERTION, REASON)
            except Exception as e:  # noqa: BLE001 - no IOKit: caffeinate, tied to this process
                self.log(f"(keep awake: IOKit unavailable: {e}; using caffeinate)")
                self.assertion = None
            if self.assertion is None:
                try:
                    self.process = self._spawn(["caffeinate", "-d", "-i", "-w", str(os.getpid())])
                except OSError as e:
                    self.log(f"(could not keep the Mac awake: {e})")
                    return False
            return True

    def release(self) -> None:
        with self._lock:
            if self.assertion is not None:
                try:
                    self._backend.release(self.assertion)
                except Exception:  # noqa: BLE001 - it goes with the process anyway
                    pass
                self.assertion = None
            if self.process is not None:
                try:
                    self.process.terminate()
                except Exception:  # noqa: BLE001
                    pass
                self.process = None
