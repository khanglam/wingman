import pytest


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
