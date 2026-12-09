"""An upstream that answers, for tests that measure something else.

A tool that queries Prometheus fails closed when no answer comes (#3133:
not measured is rc 2), so a test about how the tool reads its conf.d tree
must give it a Prometheus that answers — empty, well-formed answers from
``test_json_stdout_contract._StubHandler``, the one stub of the suite.
"""
from __future__ import annotations

import functools
import os
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import test_json_stdout_contract as _jsc  # noqa: E402  (tests/shared on sys.path)


@functools.lru_cache(maxsize=None)
def url() -> str:
    """Base URL of the stub, started once per process (daemon threads)."""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _jsc._StubHandler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}"


def diagnose(base: str | None = None, path: str = "/api/v1/query?query=up") -> str:
    """One line saying who answers on the stub's port right now (#3939).

    For a failure message: a tool run against the stub that reports an
    HTTP error cannot show us the response headers, so this asks the same
    port again and reports the status and ``X-Stub`` it gets back against
    this process's pid. ``X-Stub`` equal to our pid means our own stub
    answered; another pid or no header means something else did. It is one
    later request, not the failed one — a transient cause may not repeat.
    """
    base = base or url()
    me = os.getpid()
    try:
        with urllib.request.urlopen(base + path, timeout=5) as resp:  # noqa: S310  (loopback stub)
            status, headers = resp.status, resp.headers
    except urllib.error.HTTPError as exc:
        status, headers = exc.code, exc.headers
    except OSError as exc:
        return f"stub probe {base}{path}: no answer ({exc!r}); this pid={me}"
    stub = headers.get(_jsc.STUB_HEADER) if headers is not None else None
    if stub is None:
        who = f"no {_jsc.STUB_HEADER} header: not a suite stub"
    elif stub == str(me):
        who = "this process's stub"
    else:
        who = f"a stub of another process (pid {stub})"
    return (f"stub probe {base}{path}: HTTP {status}, "
            f"{_jsc.STUB_HEADER}={stub!r}, this pid={me} -> {who}")
