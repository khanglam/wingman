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


BROWSER_METHODS = ("is_browser", "handlers", "permission", "send", "load_in", "open", "shown")
_REAL_BROWSERS: dict = {}


@pytest.fixture
def real_browser_code(monkeypatch):
    """MacBrowsers' real methods back, for a test that fakes the AppKit, Foundation and Accessibility objects they
    use (sys.modules), so their own code runs and still nothing reaches a browser."""
    from wingman.browsers import MacBrowsers

    for name, fn in _REAL_BROWSERS.items():
        monkeypatch.setattr(MacBrowsers, name, fn)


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
    keeping awake uses a fake IOKit, by default; the local Ollama's tag list has every model as a local tag. The runner's frame reader (the address of the web area an element is
    in) answers "" by default. caffeinate (the fallback), Accessibility's web-area walk, Quartz's window list and the
    focused window's title and frame are never reached: a test that reaches one fails, even where the engine would
    swallow the error (a test that needs one gives its own fake)."""
    import Quartz

    from wingman import perception, runner
    from wingman.live import engine, engine_parts, keepawake

    reached: list[str] = []

    def no_caffeinate(argv):
        reached.append(" ".join(argv))
        raise AssertionError(f"a test tried to start {argv[0]}")

    def never(name):
        def reach(*args, **kwargs):
            reached.append(name)
            raise AssertionError(f"a test reached {name}")
        return reach

    monkeypatch.setattr(engine_parts, "_secure_input_pid", lambda: None)
    # every Ollama model a test names is pulled into this Mac's Ollama, as a local tag (no HTTP to it)
    from wingman.model_list import Available

    monkeypatch.setattr(engine_parts, "ollama_tag", lambda base_url, model: Available(model))
    monkeypatch.setattr(keepawake, "_IOKit", _FakePower)
    monkeypatch.setattr(keepawake, "_caffeinate", no_caffeinate)
    monkeypatch.setattr(runner, "_frame_url", lambda el: "")
    monkeypatch.setattr(perception, "_web_area_above", never("Accessibility (perception._web_area_above)"))
    monkeypatch.setattr(Quartz, "CGWindowListCopyWindowInfo", never("Quartz.CGWindowListCopyWindowInfo"))
    from wingman.browsers import MacBrowsers

    for name in BROWSER_METHODS:  # no test opens a page or reads a browser
        _REAL_BROWSERS.setdefault(name, MacBrowsers.__dict__[name])
        monkeypatch.setattr(MacBrowsers, name, never(f"the real browsers (MacBrowsers.{name})"))
    for module in (engine, engine_parts):
        monkeypatch.setattr(module, "_focused_title", never("Accessibility (the focused window's title)"))
        monkeypatch.setattr(module, "_focused_frame", never("Accessibility (the focused window's frame)"))
    yield
    assert not reached, f"a test reached the real system: {reached}"


@pytest.fixture(autouse=True)
def _ledger_in_memory(monkeypatch):
    """Every test starts with an empty spend ledger kept in memory (no <home>/spend.json is read or written unless a
    test makes a ledger with a path of its own), hosted models' health afresh with no back-off waits, and no model
    client counted as used by an earlier test."""
    from wingman import models
    from wingman.live import spend

    monkeypatch.setattr(spend, "_path_for", lambda home: None)
    spend.use(spend.Spend())
    monkeypatch.setattr(models, "health", models.Health(backoff=()))
    models.forget_clients()
    yield
    spend.use(None)
    models.forget_clients()
