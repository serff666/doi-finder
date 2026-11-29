"""A rate-limited source must not turn a lookup into a twenty-minute wait.

What happened on the user's machine: OpenAlex answers 429 with Retry-After ~60 s when no API key is
configured. Http.get_json honoured that header (capped at 60 s) and retried 3 times, per row, and the
"calm" second sweep did it again — one row took 183 s, so a 10-title lookup looked frozen at 6/10.
"""
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("DOIFINDER_DATA", tempfile.mkdtemp())

import doi_engine as de  # noqa: E402
import netpolicy  # noqa: E402


class FakeResponse:
    def __init__(self, payload: str):
        self.payload = payload.encode()

    def read(self):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _too_many(url: str, retry_after: str = "60"):
    hdrs = urllib.request.Request(url).headers
    hdrs["Retry-After"] = retry_after
    return urllib.error.HTTPError(url, 429, "Too Many Requests", hdrs, None)


def test_openalex_429_does_not_wait_out_its_retry_after(monkeypatch):
    netpolicy.clear_cooldowns()

    def fake_urlopen(req, timeout=None):
        raise _too_many(req.full_url)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    http = de.Http(timeout=6)
    t0 = time.time()
    try:
        http.get_json("https://api.openalex.org/works?search=x")
        raise AssertionError("should have raised")
    except RuntimeError:
        pass
    took = time.time() - t0
    assert took < 3, f"an OpenAlex 429 still cost {took:.1f}s"
    assert netpolicy.cooling("api.openalex.org") > 0, "the host should be cooling down"


def test_a_cooling_host_is_skipped_without_a_request(monkeypatch):
    netpolicy.clear_cooldowns()
    netpolicy.cool_host("api.openalex.org", 600, "HTTP 429")
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        return FakeResponse('{"results": []}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    t0 = time.time()
    try:
        de.Http().get_json("https://api.openalex.org/works?search=x")
        raise AssertionError("should have raised")
    except RuntimeError:
        pass
    assert time.time() - t0 < 1
    assert calls == [], "a cooling host must not be called again"


def test_lookup_with_a_dead_openalex_finishes_quickly(monkeypatch):
    """End to end: Crossref answers, OpenAlex is 429 — the batch must not sit on OpenAlex."""
    netpolicy.clear_cooldowns()
    crossref = {"message": {"items": [{
        "DOI": "10.1234/abc", "title": ["Some paper title"],
        "issued": {"date-parts": [[2020]]}, "container-title": ["J. Test"],
        "author": [{"given": "A", "family": "B"}], "type": "journal-article",
    }]}}

    def fake_urlopen(req, timeout=None):
        url = req.full_url
        if "api.openalex.org" in url:
            raise _too_many(url)
        return FakeResponse(json.dumps(crossref))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    entries = [{"n": i + 1, "title": f"Some paper title {i}", "input": f"Some paper title {i}"}
               for i in range(8)]
    t0 = time.time()
    rows = de.lookup_all(entries, workers=3)
    took = time.time() - t0
    assert len(rows) == 8
    assert took < 15, f"lookup took {took:.1f}s with OpenAlex rate-limited"


def test_retry_after_is_capped():
    err = _too_many("https://api.crossref.org/works?q=x", "600")
    assert netpolicy.retry_after(err) <= 20
    assert netpolicy.retry_after(err, cap=5) <= 5
