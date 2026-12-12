"""The suite's fake Prometheus names the process that answered (#3939).

An intermittent ``HTTP Error 500`` came from the stub URL with no path in
``_stub_payload`` that returns 500, so "who answered" had no answer. Every
response of the stub now carries ``X-Stub: <pid>`` — including the error
replies ``http.server`` writes by itself — and ``_stub_upstream.diagnose``
turns that into one line for a failure message.
"""
from __future__ import annotations

import http.client
import os
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import _stub_upstream  # noqa: E402  (tests/shared on sys.path)
import test_json_stdout_contract as _jsc  # noqa: E402


def _request(base: str, method: str, target: str) -> http.client.HTTPResponse:
    u = urllib.parse.urlsplit(base)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
    conn.request(method, target)
    resp = conn.getresponse()
    resp.read()
    conn.close()
    return resp


def test_every_stub_answer_names_this_pid():
    base = _stub_upstream.url()
    for method, target in [("GET", "/api/v1/query?query=up"),
                           ("GET", "/api/v2/status"),
                           ("POST", "/v1/data/x/violations"),
                           ("DELETE", "/api/v2/silence/abc")]:
        resp = _request(base, method, target)
        assert resp.getheader(_jsc.STUB_HEADER) == str(os.getpid()), (method, target, resp.status)


def test_error_replies_written_by_http_server_carry_the_header_too():
    # PUT has no do_PUT: BaseHTTPRequestHandler answers 501 via send_error,
    # without going through _respond.
    resp = _request(_stub_upstream.url(), "PUT", "/api/v1/query")
    assert resp.status == 501
    assert resp.getheader(_jsc.STUB_HEADER) == str(os.getpid())


def test_diagnose_says_our_stub_answered():
    line = _stub_upstream.diagnose()
    assert "HTTP 200" in line and f"{_jsc.STUB_HEADER}='{os.getpid()}'" in line, line
    assert "this process's stub" in line, line


class _Foreign500(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):  # noqa: N802
        self.send_response(500)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def test_diagnose_tells_a_foreign_500_apart():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Foreign500)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        line = _stub_upstream.diagnose(f"http://127.0.0.1:{srv.server_address[1]}")
    finally:
        srv.shutdown()
        srv.server_close()
    assert "HTTP 500" in line and "not a suite stub" in line, line
