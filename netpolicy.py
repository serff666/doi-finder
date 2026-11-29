"""Shared network etiquette for the metadata APIs.

Why this exists (rules as of 2026):
  * OpenAlex requires a free API key (api_key=...) for real use; `mailto` alone
    no longer buys anything. Without a key the daily quota is a tiny demo budget.
  * Crossref limits by request type: list queries 3 req/s (polite, i.e. with a
    mailto) or 1 req/s (public); single-record lookups 10 req/s polite, 5 public.
    Concurrency is 3 (polite) or 1 (public). Exceeding it gets you blocked.
  * Unpaywall needs a real contact email in every request.

Every module routes its URLs through prepare() and wraps the request in gate().
"""
from __future__ import annotations

import contextlib
import threading
import time
import urllib.parse

_state = {"openalex_key": "", "email": "", "core_key": ""}


def set_openalex_key(key: str) -> None:
    _state["openalex_key"] = (key or "").strip()


def set_core_key(key: str) -> None:
    _state["core_key"] = (key or "").strip()


def core_key() -> str:
    return _state["core_key"]


def set_email(email: str) -> None:
    _state["email"] = (email or "").strip()


def email() -> str:
    return _state["email"]


def _host_path(url: str):
    p = urllib.parse.urlsplit(url)
    return (p.hostname or "").lower(), p.path, p.query


def prepare(url: str, mailto: str = "") -> str:
    """Add api_key (OpenAlex) or mailto (Crossref) when we have them and the URL lacks them."""
    host, _path, query = _host_path(url)
    extra = {}
    if host == "api.openalex.org" and _state["openalex_key"] and "api_key=" not in query:
        extra["api_key"] = _state["openalex_key"]
    elif host == "api.crossref.org" and "mailto=" not in query:
        m = mailto or _state["email"]
        if m:
            extra["mailto"] = m
    if not extra:
        return url
    return url + ("&" if "?" in url else "?") + urllib.parse.urlencode(extra)


class _Gate:
    def __init__(self, per_second: float, concurrency: int):
        self.interval = 1.0 / per_second
        self.sem = threading.Semaphore(concurrency)
        self.lock = threading.Lock()
        self.next_at = 0.0

    def _stopped(self, stop) -> bool:
        try:
            return bool(stop is not None and stop.is_set())
        except Exception:  # noqa: BLE001
            return False

    @contextlib.contextmanager
    def hold(self, stop=None):
        """Wait for a slot and for the polite interval; give up at once when the job is stopped."""
        end = None
        while not self.sem.acquire(timeout=0.2):
            if self._stopped(stop):
                raise Cancelled("stopped by user while waiting for the Crossref slot")
        try:
            with self.lock:
                now = time.monotonic()
                wait = self.next_at - now
                self.next_at = max(now, self.next_at) + self.interval
            if wait > 0:
                end = time.monotonic() + wait
                while True:
                    left = end - time.monotonic()
                    if left <= 0:
                        break
                    if self._stopped(stop):
                        raise Cancelled("stopped by user while waiting for the Crossref slot")
                    time.sleep(min(0.2, left))
            yield
        finally:
            self.sem.release()


class Cancelled(BaseException):
    """Raised by the polite gate when the job was stopped while waiting for a request slot.

    BaseException so the callers' `except Exception` (which turn failures into per-row errors) do not
    swallow a 停止; doi_engine.Http turns it into its own Stopped.
    """


# slightly under the published limits, so jitter never tips us over
_GATES = {
    ("crossref", "list", True): _Gate(2.8, 3),
    ("crossref", "list", False): _Gate(0.9, 1),
    ("crossref", "one", True): _Gate(9.0, 3),
    ("crossref", "one", False): _Gate(4.5, 1),
}


def _is_list(path: str, query: str) -> bool:
    # /works/<doi> is a single record; /works?..., /journals/<issn>/works?... are lists
    parts = [p for p in path.split("/") if p]
    if parts[:1] == ["works"] and len(parts) >= 2:
        return False
    return True


@contextlib.contextmanager
def gate(url: str, mailto: str = "", stop=None):
    host, path, query = _host_path(url)
    if host != "api.crossref.org":
        yield
        return
    polite = bool(mailto or _state["email"] or "mailto=" in query)
    kind = "list" if _is_list(path, query) else "one"
    with _GATES[("crossref", kind, polite)].hold(stop):
        yield


def retry_after(err, default: float = 5.0, cap: float = 20.0) -> float:
    """Seconds to wait after an HTTP 429/503, honouring Retry-After when present.

    Capped: a service that asks for 60 s is telling us to go away, not to sleep through the batch.
    """
    try:
        v = err.headers.get("Retry-After")
        if v:
            return min(float(v), cap)
    except Exception:  # noqa: BLE001
        pass
    return default


# ---- hosts that told us to back off -------------------------------------------------------------
# OpenAlex now needs a free API key; without one it answers 429 with a Retry-After of ~60 s on every
# fallback request. Retrying that per row turned a 10-title lookup into 20+ minutes. Once a host says
# "too many requests", stop calling it for a while instead of paying the wait again and again.
_COOLDOWN: dict[str, tuple[float, str]] = {}
_COOLDOWN_LOCK = threading.Lock()


def host_of(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def cool_host(host: str, seconds: float, reason: str = "") -> None:
    with _COOLDOWN_LOCK:
        _COOLDOWN[host] = (time.monotonic() + seconds, reason)


def cooling(host: str) -> float:
    """Seconds left before this host may be called again (0 when it is fine)."""
    with _COOLDOWN_LOCK:
        until, _reason = _COOLDOWN.get(host, (0.0, ""))
        return max(0.0, until - time.monotonic())


def clear_cooldowns() -> None:
    with _COOLDOWN_LOCK:
        _COOLDOWN.clear()
