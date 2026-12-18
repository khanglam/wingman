import pytest


@pytest.fixture(autouse=True)
def _no_real_window_list(monkeypatch):
    """No test reads the window server or Accessibility for the real-cursor and key-target checks: the window list
    cannot be read (a real click is refused: a test that clicks gives its backend a landing) and the focused
    window's number is unknown, by default (a test that needs it sets it on its engine)."""
    from wingman.live import engine_parts, own_windows

    def no_window_server(point, window=None, pid=None):
        raise RuntimeError("tests never read the window server")

    monkeypatch.setattr(own_windows, "landing", no_window_server)
    monkeypatch.setattr(engine_parts, "_focused_window_id", lambda pid: None)  # unknown: keys matched by title
    yield


@pytest.fixture(autouse=True)
def _no_real_keychain():
    """No test reads or writes the real login Keychain: every one starts with an empty fake."""
    from wingman import secrets

    secrets.use_backend(secrets.FakeKeychain())
    yield
    secrets.use_backend(None)


@pytest.fixture(autouse=True)
def _no_real_handshakes(monkeypatch):
    """The inspection check (net.py) may only reach this machine in tests: never a real host. Its cache and the live
    log's notice start empty."""
    import socket

    from wingman import net

    def loopback_only(address, *args, **kwargs):
        if address[0] not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"a test tried a TLS handshake with {address[0]}")
        return socket.create_connection(address, *args, **kwargs)

    monkeypatch.setattr(net, "_connect", loopback_only)
    net.forget()
    net.watch(None)
    yield
    net.forget()
    net.watch(None)


class _FakePower:
    """keepawake's IOKit for tests: an assertion is a number, nothing is asked of the system."""

    def __init__(self):
        self.held: set[int] = set()

    def create(self, kind, reason):
        aid = len(self.held) + 1
        self.held.add(aid)
        return aid

    def release(self, aid):
        self.held.discard(aid)
        return True


@pytest.fixture(autouse=True)
def _no_real_system(monkeypatch):
    """No test reads the login session or takes a power assertion: the secure-input reader says no app holds it and
    keeping awake uses a fake IOKit, by default. caffeinate (the fallback) is never started: a test that reaches it
    fails, even where the engine would swallow the error."""
    from wingman.live import engine_parts, keepawake

    reached: list[str] = []

    def no_caffeinate(argv):
        reached.append(" ".join(argv))
        raise AssertionError(f"a test tried to start {argv[0]}")

    monkeypatch.setattr(engine_parts, "_secure_input_pid", lambda: None)
    monkeypatch.setattr(keepawake, "_IOKit", _FakePower)
    monkeypatch.setattr(keepawake, "_caffeinate", no_caffeinate)
    yield
    assert not reached, f"a test reached the real system: {reached}"
