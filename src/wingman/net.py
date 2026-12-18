"""Outbound HTTP: every client trusts what the Mac trusts.

Python's bundled CA list is not the macOS Keychain. On a network that inspects HTTPS (a corporate proxy re-signs
every site with its own root, which IT installs in the Keychain), a call with the bundled list fails with
CERTIFICATE_VERIFY_FAILED while Safari and Chrome work. `truststore` verifies against the system store instead, so
Wingman trusts exactly what the browsers do. Plain http (a local Ollama) never uses it.
"""

from __future__ import annotations

import ssl
from functools import cache

import httpx
import truststore


@cache
def system_trust() -> ssl.SSLContext:
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def http_client(**kwargs) -> httpx.Client:
    """An httpx.Client that verifies certificates against the macOS trust store."""
    return httpx.Client(verify=system_trust(), **kwargs)


def get(url: str, **kwargs) -> httpx.Response:
    with http_client(timeout=kwargs.pop("timeout", 5.0)) as http:
        return http.get(url, **kwargs)


def tls_inspected(host: str, port: int = 443, timeout: float = 5.0) -> bool:
    """Whether HTTPS to `host` is inspected here: its certificate chain verifies against the Mac's trust store but not
    against certifi's public roots (a proxy re-signing with a root that IT installed). False when the public roots
    verify it. Raises OSError when the host cannot be reached, ssl.SSLError when neither store trusts it."""
    import socket

    import certifi

    def handshake(ctx: ssl.SSLContext) -> None:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=host):
                pass

    try:
        handshake(ssl.create_default_context(cafile=certifi.where()))
        return False
    except ssl.SSLCertVerificationError:
        handshake(system_trust())  # raises if the Mac does not trust it either
        return True


def tls_problem(error: BaseException, host: str) -> str:
    """A certificate failure in plain words with what to do about it, else ""."""
    e: BaseException | None = error
    while e is not None and not isinstance(e, ssl.SSLCertVerificationError):
        e = e.__cause__ or e.__context__
    if e is None:
        return ""
    reason = getattr(e, "verify_message", "") or str(e)
    return (f"{host}'s security certificate is not trusted by this Mac ({reason}). If you are on a work network "
            "that inspects HTTPS, its root certificate has to be installed and trusted in Keychain Access; "
            "otherwise the network may be intercepting the connection")
