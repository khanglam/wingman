"""Outbound HTTPS trusts the macOS trust store, and a certificate failure is said plainly, with no retry. Fakes only:
the real check against ollama.com is a manual run (see net.py)."""

import ssl

import httpx
import pytest
import truststore

from wingman import advisor as adv
from wingman import net
from wingman.models import ModelError, check_reachable, make_client
from wingman.settings_model import Settings


def cert_error(request):
    try:
        raise ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable "
                                              "to get local issuer certificate")
    except ssl.SSLCertVerificationError as e:
        raise httpx.ConnectError(str(e)) from e


def test_every_client_verifies_against_the_system_trust_store():
    assert isinstance(net.system_trust(), truststore.SSLContext)
    with net.http_client() as http:
        assert http._transport._pool._ssl_context is net.system_trust()


def test_a_cloud_call_with_an_untrusted_certificate_says_what_to_do_and_is_not_retried(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "test-key-A1")
    p = adv.profile_for("ollama-cloud", Settings())
    tries = []

    def handler(request):
        tries.append(request)
        cert_error(request)
    with pytest.raises(ModelError) as e:
        make_client(p, httpx.MockTransport(handler)).complete("s", "u")
    assert len(tries) == 1
    said = str(e.value)
    assert "ollama.com's security certificate is not trusted by this Mac" in said
    assert "Keychain Access" in said and "no network" not in said


def test_the_status_line_says_the_same(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "test-key-A1")
    p = adv.profile_for("ollama-cloud", Settings())
    assert "certificate is not trusted by this Mac" in check_reachable(p, httpx.MockTransport(cert_error))


def test_other_connection_errors_are_not_called_certificate_problems():
    assert net.tls_problem(httpx.ConnectError("nodename nor servname provided"), "ollama.com") == ""


# ---------------------------------------------------------------------------------------------- inspected connections
# Real TLS handshakes with a server on this machine presenting fake chains (tests/data/tls, made with openssl for the
# made-up host api.wingman.test): "corp" re-signed by a fake proxy root that only the "Mac" trusts, "public" signed
# by a root in the "public" bundle, "stranger" trusted by neither. No request is ever sent: the server records any.

import socket  # noqa: E402
import threading  # noqa: E402
from pathlib import Path  # noqa: E402

TLS = Path(__file__).parent / "data" / "tls"
HOST = "api.wingman.test"


class Server:
    def __init__(self, chain: str):
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(TLS / f"{chain}-chain.pem", TLS / f"{chain}-leaf.key")
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.received = b""
        self.handshakes = 0
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            try:
                with self.ctx.wrap_socket(conn, server_side=True) as tls:
                    self.handshakes += 1
                    tls.settimeout(0.3)
                    try:
                        self.received += tls.recv(1024)
                    except (TimeoutError, ssl.SSLError, OSError):
                        pass
            except (ssl.SSLError, OSError):
                self.handshakes += 1  # the client gave up on the certificate

    def close(self):
        self.sock.close()


def stores():
    public = ssl.create_default_context(cafile=str(TLS / "public-root.pem"))
    mac = ssl.create_default_context(cafile=str(TLS / "public-root.pem"))
    mac.load_verify_locations(cafile=str(TLS / "corp-root.pem"))  # IT installed the proxy's root on this Mac
    return public, mac


def check(server):
    public, mac = stores()
    return lambda host: net.tls_inspected(host, server.port, 2.0, public=public, system=mac, address="127.0.0.1")


def test_a_chain_only_the_macs_store_trusts_is_inspected_and_said_in_one_line():
    server = Server("corp")
    try:
        found = net.inspection(HOST, check(server))
    finally:
        server.close()
    assert found.inspected is True
    assert found.line() == ("Connections to api.wingman.test are inspected on this network: your key and what you "
                            "send are visible to it.")
    assert server.received == b""  # handshakes only: no request, no key


def test_a_chain_the_public_roots_verify_is_not_inspected():
    server = Server("public")
    try:
        found = net.inspection(HOST, check(server))
    finally:
        server.close()
    assert found.inspected is False and found.line() == "" and server.received == b""


def test_a_chain_nobody_trusts_is_unknown_not_inspected():
    server = Server("stranger")
    try:
        found = net.inspection(HOST, check(server))
    finally:
        server.close()
    assert found.inspected is None and "trust" in found.problem


def test_checked_once_per_host_per_session_and_settings_only_reads_the_cache():
    calls = []
    assert net.known("openrouter.ai") is None  # nothing checked yet: Settings shows nothing, contacts nobody
    for _ in range(3):
        net.inspection("openrouter.ai", lambda h: calls.append(h) or True)
    assert calls == ["openrouter.ai"] and net.known("openrouter.ai").inspected is True


def test_the_live_log_says_it_once_per_host_before_the_first_send():
    said = []
    assert net.before_send("https://openrouter.ai/api/v1/chat/completions", lambda h: True) is None  # not watching
    net.watch(said.append)
    for _ in range(3):
        net.before_send("https://openrouter.ai/api/v1/chat/completions", lambda h: True)
    net.before_send("https://api.openai.com/v1/responses", lambda h: False)
    net.before_send("http://localhost:11434/api/chat", lambda h: pytest.fail("this Mac is never checked"))
    assert said == ["🔍 Connections to openrouter.ai are inspected on this network: your key and what you send are "
                    "visible to it."]


def test_a_cloud_call_checks_before_its_first_request(monkeypatch):
    """models.py: the check runs before the request leaves (here with a fake check and a fake transport)."""
    monkeypatch.setenv("OLLAMA_API_KEY", "test-key-A1")
    order, said = [], []
    net.watch(said.append)
    monkeypatch.setattr(net, "tls_inspected", lambda host, *a, **k: order.append(("check", host)) or True)

    def handler(request):
        order.append(("request", request.url.host))
        return httpx.Response(200, json={"message": {"content": "ok"}, "done": True})
    p = adv.profile_for("ollama-cloud", Settings())
    make_client(p, httpx.MockTransport(handler)).complete("s", "u")
    assert order[:2] == [("check", "ollama.com"), ("request", "ollama.com")] and len(said) == 1


def test_no_test_can_handshake_with_a_real_host():
    with pytest.raises(AssertionError, match="openrouter.ai"):
        net._connect(("openrouter.ai", 443), timeout=1)


def test_settings_rows_say_it_only_once_known_and_never_check_themselves(monkeypatch):
    from wingman import settings_model as sm
    from wingman.config import ModelProfile

    monkeypatch.setattr(net, "tls_inspected", lambda *a, **k: pytest.fail("Settings must not check"))
    secrets_source = lambda p: "keychain"  # noqa: E731
    assert sm.key_status("openrouter", secrets_source) == "Saved in Keychain"
    net.inspection("openrouter.ai", lambda h: True)  # found during this session (a send, a Test, doctor)
    assert sm.key_status("openrouter", secrets_source) == (
        "Saved in Keychain Connections to openrouter.ai are inspected on this network: your key and what you send "
        "are visible to it.")
    option = sm.ModelOption("or", "or", "openrouter", ModelProfile(name="or", provider="openrouter", model="x/y"))
    assert ("Connections to openrouter.ai are inspected on this network: your key and what you send are visible to "
            "it.") in sm.role_note("deliberate", option, secrets_source)
    local = sm.ModelOption("q", "q", "", ModelProfile(name="q", provider="ollama", model="qwen4"))
    assert sm.role_note("deliberate", local, secrets_source) == "Runs on this Mac. Nothing leaves it."
