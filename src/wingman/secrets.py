"""API keys for cloud models, kept in the macOS login Keychain.

A key is a generic-password item: service "wingman", account = the provider id. `get` falls back to the provider's
environment variable when the Keychain has none. Keys never go into prefs, config or logs: run `redact` over any
text that might contain one (an error body, an exception) before it is shown or written.

The Keychain is reached through Security.framework with ctypes, so a key is handed over in memory, never on a
command line (`security add-generic-password -w KEY` would show it in the process list). Tests swap in
`FakeKeychain` with `use_backend`.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import re
import threading
from dataclasses import dataclass

SERVICE = "wingman"


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    env: str


PROVIDERS: dict[str, Provider] = {p.id: p for p in (
    Provider("anthropic", "Anthropic", "ANTHROPIC_API_KEY"),
    Provider("openai", "OpenAI", "OPENAI_API_KEY"),
    Provider("openrouter", "OpenRouter", "OPENROUTER_API_KEY"),
    Provider("ollama-cloud", "Ollama Cloud", "OLLAMA_API_KEY"),
)}


def _provider(provider: str) -> Provider:
    try:
        return PROVIDERS[provider]
    except KeyError:
        raise KeyError(f"unknown provider {provider!r}; known: {', '.join(PROVIDERS)}") from None


class KeychainError(RuntimeError):
    pass


class FakeKeychain:
    """In-memory stand-in for the Keychain (tests)."""

    def __init__(self, items: dict[tuple[str, str], str] | None = None) -> None:
        self.items: dict[tuple[str, str], str] = dict(items or {})

    def find(self, service: str, account: str) -> str | None:
        return self.items.get((service, account))

    def exists(self, service: str, account: str) -> bool:
        return (service, account) in self.items

    def store(self, service: str, account: str, secret: str) -> None:
        self.items[(service, account)] = secret

    def remove(self, service: str, account: str) -> bool:
        return self.items.pop((service, account), None) is not None


class MacKeychain:
    """The login Keychain through Security.framework (SecKeychain generic-password calls)."""

    NOT_FOUND = -25300  # errSecItemNotFound

    def __init__(self) -> None:
        sec = ctypes.cdll.LoadLibrary(ctypes.util.find_library("Security") or
                                      "/System/Library/Frameworks/Security.framework/Security")
        cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation") or
                                     "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        u32, vp, cp = ctypes.c_uint32, ctypes.c_void_p, ctypes.c_char_p
        sec.SecKeychainFindGenericPassword.argtypes = [vp, u32, cp, u32, cp, ctypes.POINTER(u32),
                                                       ctypes.POINTER(vp), ctypes.POINTER(vp)]
        sec.SecKeychainAddGenericPassword.argtypes = [vp, u32, cp, u32, cp, u32, cp, ctypes.POINTER(vp)]
        sec.SecKeychainItemModifyAttributesAndData.argtypes = [vp, vp, u32, cp]
        sec.SecKeychainItemDelete.argtypes = [vp]
        sec.SecKeychainItemFreeContent.argtypes = [vp, vp]
        for fn in ("SecKeychainFindGenericPassword", "SecKeychainAddGenericPassword",
                   "SecKeychainItemModifyAttributesAndData", "SecKeychainItemDelete", "SecKeychainItemFreeContent"):
            getattr(sec, fn).restype = ctypes.c_int32
        cf.CFRelease.argtypes = [vp]
        cf.CFRelease.restype = None
        self._sec, self._cf = sec, cf

    def _find(self, service: str, account: str, want_data: bool):
        s, a = service.encode(), account.encode()
        length, data, item = ctypes.c_uint32(0), ctypes.c_void_p(), ctypes.c_void_p()
        status = self._sec.SecKeychainFindGenericPassword(
            None, len(s), s, len(a), a,
            ctypes.byref(length) if want_data else None, ctypes.byref(data) if want_data else None,
            ctypes.byref(item))
        if status == self.NOT_FOUND:
            return None, None
        if status != 0:
            raise KeychainError(f"Keychain lookup failed (OSStatus {status})")
        secret = None
        if want_data and data.value:
            secret = ctypes.string_at(data, length.value).decode("utf-8", "replace")
            self._sec.SecKeychainItemFreeContent(None, data)
        return item, secret

    def find(self, service: str, account: str) -> str | None:
        item, secret = self._find(service, account, want_data=True)
        if item:
            self._cf.CFRelease(item)
        return secret

    def exists(self, service: str, account: str) -> bool:
        item, _ = self._find(service, account, want_data=False)  # no data asked: never decrypts, never prompts
        if item:
            self._cf.CFRelease(item)
            return True
        return False

    def store(self, service: str, account: str, secret: str) -> None:
        data = secret.encode()
        item, _ = self._find(service, account, want_data=False)
        if item:
            try:
                status = self._sec.SecKeychainItemModifyAttributesAndData(item, None, len(data), data)
            finally:
                self._cf.CFRelease(item)
        else:
            s, a = service.encode(), account.encode()
            status = self._sec.SecKeychainAddGenericPassword(None, len(s), s, len(a), a, len(data), data, None)
        if status != 0:
            raise KeychainError(f"Keychain save failed (OSStatus {status})")

    def remove(self, service: str, account: str) -> bool:
        item, _ = self._find(service, account, want_data=False)
        if not item:
            return False
        try:
            status = self._sec.SecKeychainItemDelete(item)
        finally:
            self._cf.CFRelease(item)
        if status != 0:
            raise KeychainError(f"Keychain delete failed (OSStatus {status})")
        return True


_lock = threading.Lock()
_backend = None
_seen: set[str] = set()   # every key value read or saved in this process, for redact()


def _keychain():
    global _backend
    with _lock:
        if _backend is None:
            _backend = MacKeychain()
        return _backend


def use_backend(backend) -> None:
    """Swap the Keychain (tests: FakeKeychain()); None = the real one on next use."""
    global _backend
    with _lock:
        _backend = backend
        _seen.clear()


def _remember(key: str | None) -> str | None:
    if key:
        _seen.add(key)
    return key


def get(provider: str) -> str | None:
    """The provider's key: the Keychain first, then its environment variable; None when neither has one."""
    p = _provider(provider)
    try:
        key = _keychain().find(SERVICE, p.id)
    except (OSError, KeychainError):
        key = None
    return _remember(key or os.environ.get(p.env) or None)


def set(provider: str, key: str) -> None:  # noqa: A001 - the module's API is get/set/delete/has
    p = _provider(provider)
    key = key.strip()
    if not key:
        raise ValueError("empty key")
    _keychain().store(SERVICE, p.id, key)
    _remember(key)


def delete(provider: str) -> bool:
    """Remove the saved key; True when there was one. The environment variable, if any, is untouched."""
    p = _provider(provider)
    old = _keychain().find(SERVICE, p.id)
    removed = _keychain().remove(SERVICE, p.id)
    if old:
        _seen.add(old)  # still scrubbed from anything printed later in this process
    return removed


def has(provider: str) -> bool:
    """A key is available (Keychain or environment), without reading the secret out of the Keychain."""
    return source(provider) is not None


def source(provider: str) -> str | None:
    """Where the key comes from: "keychain", "env", or None."""
    p = _provider(provider)
    try:
        if _keychain().exists(SERVICE, p.id):
            return "keychain"
    except (OSError, KeychainError):
        pass
    return "env" if os.environ.get(p.env) else None


# Shapes of provider keys, scrubbed even when the value was never seen in this process.
_KEY_SHAPES = re.compile(r"\b(sk-ant-[A-Za-z0-9_\-]{8,}|sk-or-[A-Za-z0-9_\-]{8,}|sk-(?:proj-)?[A-Za-z0-9_\-]{16,})")
_AUTH_HEADER = re.compile(r"(?i)((?:x-api-key|authorization)\s*[:=]\s*[\"']?(?:bearer\s+)?)[^\s\"',}]+")


def redact(text: str) -> str:
    """`text` with every known key value, key-shaped token and auth header value replaced by "[key hidden]"."""
    if not text:
        return text
    known = {*_seen, *(os.environ.get(p.env) or "" for p in PROVIDERS.values())}
    for key in sorted((k for k in known if len(k) >= 8), key=len, reverse=True):
        text = text.replace(key, "[key hidden]")
    text = _KEY_SHAPES.sub("[key hidden]", text)
    return _AUTH_HEADER.sub(lambda m: m.group(1) + "[key hidden]", text)
