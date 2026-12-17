import pytest


@pytest.fixture(autouse=True)
def _no_real_keychain():
    """No test reads or writes the real login Keychain: every one starts with an empty fake."""
    from wingman import secrets

    secrets.use_backend(secrets.FakeKeychain())
    yield
    secrets.use_backend(None)
