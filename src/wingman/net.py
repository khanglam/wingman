"""Outbound HTTP: every client trusts what the Mac trusts.

Python's bundled CA list is not the macOS Keychain. On a network that inspects HTTPS (a corporate proxy re-signs
every site with its own root, which IT installs in the Keychain), a call with the bundled list fails with
CERTIFICATE_VERIFY_FAILED while Safari and Chrome work. `truststore` verifies against the system store instead, so
Wingman trusts exactly what the browsers do. Plain http (a local Ollama) never uses it.

The flip side: on such a network the proxy reads everything, keys included, and trusting the Mac makes that silent.
`inspection(host)` says whether it is happening (the chain verifies only with the Mac's store, not with certifi's
public roots), with TLS handshakes only, once per host per session; doctor, Settings and the live log say it in one
line (`Inspection.line`).
"""

from __future__ import annotations

import socket
import ssl
import threading
from dataclasses import dataclass
from functools import cache
from typing import Callable
from urllib.parse import urlsplit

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


# Every handshake of the inspection check goes through this (tests replace it to allow only this machine).
_connect = socket.create_connection
LOCAL = {"localhost", "127.0.0.1", "::1"}


def _handshake(host: str, port: int, ctx: ssl.SSLContext, timeout: float, address: str | None = None) -> None:
    """A TLS handshake and nothing else: no HTTP request, so no key and no data is sent."""
    with _connect((address or host, port), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=host):
            pass


def tls_inspected(host: str, port: int = 443, timeout: float = 5.0, *, public: ssl.SSLContext | None = None,
                  system: ssl.SSLContext | None = None, address: str | None = None) -> bool:
    """Whether HTTPS to `host` is inspected here: the chain it presents verifies against the Mac's trust store but not
    against certifi's bundled public roots (a proxy re-signing with a root that IT installed). False when the public
    roots verify it. Raises OSError when the host cannot be reached, ssl.SSLError when neither store trusts it.
    Handshakes only. `public` / `system` / `address` are for tests (fake roots, a server on this machine)."""
    if public is None:
        import certifi

        public = ssl.create_default_context(cafile=certifi.where())
    try:
        _handshake(host, port, public, timeout, address)
        return False
    except ssl.SSLCertVerificationError:
        _handshake(host, port, system or system_trust(), timeout, address)  # raises if the Mac does not trust it either
        return True


@dataclass(frozen=True)
class Inspection:
    """What the check found for one host: inspected True / False, or None when it could not tell (problem says why)."""

    host: str
    inspected: bool | None
    problem: str = ""

    def line(self) -> str:
        """The plain line for doctor, Settings and the live log ("" when not inspected)."""
        if not self.inspected:
            return ""
        return (f"Connections to {self.host} are inspected on this network: your key and what you send are visible "
                "to it.")


_checked: dict[str, Inspection] = {}
_lock = threading.Lock()
_notice: Callable[[str], None] | None = None
_told: set[str] = set()


def inspection(host: str, check: Callable[[str], bool] | None = None) -> Inspection:
    """The inspection check for `host`, done once per session and cached (a handshake, no data sent)."""
    with _lock:
        if host in _checked:
            return _checked[host]
    try:
        found = Inspection(host, bool((check or tls_inspected)(host)))
    except ssl.SSLError as e:
        found = Inspection(host, None, f"neither the public roots nor this Mac trust {host}'s certificate ({e})")
    except OSError as e:
        return Inspection(host, None, f"could not reach {host} ({e})")  # not cached: may be offline for a moment
    with _lock:
        _checked[host] = found
    return found


def known(host: str) -> Inspection | None:
    """What this session already found for `host`, without checking (Settings opens without contacting anyone)."""
    with _lock:
        return _checked.get(host)


def forget() -> None:
    """Drop what was found (a new session; tests)."""
    with _lock:
        _checked.clear()
        _told.clear()


def watch(notice: Callable[[str], None] | None) -> None:
    """Turn on the check before the first send to each cloud host; `notice` gets the line once per inspected host
    (the live log). None turns it off. Off by default: nothing is checked unless a session asks."""
    global _notice
    _notice = notice


def before_send(url: str, check: Callable[[str], bool] | None = None) -> Inspection | None:
    """Called before a request leaves the Mac. When watching: the host's inspection (checked once, by a handshake
    before the request), and the line said once if it is inspected. Plain http and this Mac are never checked."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if _notice is None or parts.scheme != "https" or not host or host in LOCAL:
        return None
    found = inspection(host, check)
    if found.inspected:
        with _lock:
            first = host not in _told
            _told.add(host)
        if first:
            _notice(f"🔍 {found.line()}")
    return found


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
