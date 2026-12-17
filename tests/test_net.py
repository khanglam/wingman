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
    monkeypatch.setenv("OLLAMA_API_KEY", "ollama-key-1234567890")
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
    monkeypatch.setenv("OLLAMA_API_KEY", "ollama-key-1234567890")
    p = adv.profile_for("ollama-cloud", Settings())
    assert "certificate is not trusted by this Mac" in check_reachable(p, httpx.MockTransport(cert_error))


def test_other_connection_errors_are_not_called_certificate_problems():
    assert net.tls_problem(httpx.ConnectError("nodename nor servname provided"), "ollama.com") == ""
