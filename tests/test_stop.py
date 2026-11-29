"""Stopping a lookup must take effect while a network request is in flight.

The bug these cover: `停止` only set a flag that `lookup_all` checked before starting the next row.
Every row can spend minutes inside Http.get_json (25 s timeout × 3 tries, twice per title) plus a
serial "calm" retry sweep, so in a real run a 10-title lookup kept going 179 s after 停止.

A fake HTTP server that accepts the connection and never answers stands in for a stalled API: that is
exactly what the worker is doing while the user is waiting.
"""
import os
import socket
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("DOIFINDER_DATA", tempfile.mkdtemp())

import doi_engine as de  # noqa: E402


class SilentServer:
    """Accepts connections, sends nothing, keeps them open (a stalled API)."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(200)
        self.port = self.sock.getsockname()[1]
        self.conns = []
        self.stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        self.sock.settimeout(0.2)
        while not self.stop.is_set():
            try:
                c, _ = self.sock.accept()
            except OSError:
                continue
            self.conns.append(c)

    def url(self, path="/works"):
        return f"http://127.0.0.1:{self.port}{path}"

    def close(self):
        self.stop.set()
        for c in self.conns:
            try:
                c.close()
            except OSError:
                pass
        try:
            self.sock.close()
        except OSError:
            pass


def test_http_request_aborts_when_stop_is_set():
    """Http.get_json blocked on a stalled API must raise Stopped shortly after the event is set."""
    silent = SilentServer()
    try:
        ev = threading.Event()
        threading.Timer(0.8, ev.set).start()      # 停止 arrives while the request is in flight
        http = de.Http(stop=ev, timeout=30)
        t0 = time.time()
        try:
            http.get_json(silent.url())
            outcome = "returned"
        except de.Stopped:
            outcome = "Stopped"
        except Exception as e:  # noqa: BLE001
            outcome = f"{type(e).__name__}: {e}"
        took = time.time() - t0
        assert outcome == "Stopped", outcome
        assert took < 10, f"stop took {took:.1f}s"
    finally:
        silent.close()


def test_lookup_all_stops_in_flight_and_marks_unfinished_rows():
    """A row whose request was aborted is reported as stopped, and the batch stops at once."""
    silent = SilentServer()
    orig = de.Http

    class SlowHttp(orig):
        """A request that is in flight for a while and comes back as a timeout — unless 停止
        arrives first, which is what the real Http.get_json does."""

        def get_json(self, url, tries=3):
            for _ in range(40):                    # "waiting on the network"
                if self._stopped():
                    raise de.Stopped("stopped by user")
                time.sleep(0.1)
            raise RuntimeError("timed out")

    de.Http = SlowHttp
    try:
        ev = threading.Event()
        entries = [{"n": i + 1, "title": f"Title number {i}", "input": f"Title number {i}"}
                   for i in range(6)]
        result = {}
        t0 = time.time()

        def run():
            try:
                result["rows"] = de.lookup_all(entries, stop_event=ev, workers=3)
            except Exception as e:  # noqa: BLE001
                result["error"] = f"{type(e).__name__}: {e}"
            result["took"] = time.time() - t0

        t = threading.Thread(target=run, daemon=True)
        t.start()
        time.sleep(1.0)
        ev.set()
        t.join(20)
        assert not t.is_alive(), "lookup_all kept running after 停止"
        assert result["took"] < 12, f"stop took {result['took']:.1f}s"
        rows = result.get("rows") or []
        assert len(rows) == len(entries), f"rows lost: {len(rows)} of {len(entries)}"
        assert all(r["status"] == "stopped" for r in rows), [r["status"] for r in rows]
    finally:
        de.Http = orig
        silent.close()


def test_gate_wait_is_abandoned_when_stopped():
    """A row waiting for a polite-request slot must not keep the worker busy after 停止."""
    import netpolicy

    ev = threading.Event()
    ev.set()
    t0 = time.monotonic()
    # the gate would sleep for 12 polite slots here; with the stop flag it gives up at once
    for _ in range(12):
        try:
            with netpolicy.gate("https://api.crossref.org/works?query=x", "a@b.c", stop=ev):
                pass
        except netpolicy.Cancelled:
            pass
    assert time.monotonic() - t0 < 1.0


def test_stop_endpoint_marks_the_lookup_job_stopped_immediately():
    """The UI must be able to show 已停止 right away instead of waiting for the worker."""
    import server

    ev = threading.Event()
    server.JOBS["jui"] = {"cancel": ev, "state": "running", "done": 2, "total": 10, "results": []}
    try:
        server.JOBS["jui"]["cancel"].set()
        assert server.JOBS["jui"]["cancel"].is_set()
        # run_lookup_job sees the flag before starting the batch and finishes at once
        t = threading.Thread(target=server.run_lookup_job,
                             args=("jui", [{"n": 1, "title": "T", "input": "T"},
                                           {"n": 2, "title": "U", "input": "U"}], {}))
        t.start()
        t.join(10)
        assert not t.is_alive()
        assert server.JOBS["jui"]["state"] == "stopped"
    finally:
        server.JOBS.pop("jui", None)


class SlowServer:
    """Answers every request with a small JSON body, but only after `delay` seconds (a slow network)."""

    def __init__(self, delay: float):
        import http.server

        delay_s = delay

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                time.sleep(delay_s)
                body = b'{"message": {"items": []}}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/works"

    def close(self):
        self.srv.shutdown()


def test_a_slow_answer_is_not_cut_off_because_stop_is_possible():
    """Being stoppable must not shorten the request timeout: from some networks Crossref takes well over
    6 s to answer, and a 6 s cut-off turned those rows into network errors."""
    slow = SlowServer(8.0)
    try:
        http = de.Http(stop=threading.Event(), timeout=25, tries=1)
        assert http.get_json(slow.url) == {"message": {"items": []}}
    finally:
        slow.close()


def test_stop_during_a_slow_answer_is_immediate():
    slow = SlowServer(20.0)
    try:
        ev = threading.Event()
        threading.Timer(0.5, ev.set).start()
        http = de.Http(stop=ev, timeout=25, tries=1)
        t0 = time.time()
        try:
            http.get_json(slow.url)
            outcome = "returned"
        except de.Stopped:
            outcome = "Stopped"
        took = time.time() - t0
        assert outcome == "Stopped" and took < 2, (outcome, round(took, 1))
    finally:
        slow.close()
