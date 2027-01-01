"""The e2e's uninstrumented application: `serve` answers HTTP, `load` calls it.

ERROR_EVERY=N: `serve` answers every Nth request with 500; 0, none.
SLOW_EVERY=N: it takes 1.5 s over every Nth; 0, none.
"""
import http.client
import itertools
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ERROR_EVERY = int(os.environ.get("ERROR_EVERY", "0"))
SLOW_EVERY = int(os.environ.get("SLOW_EVERY", "0"))
COUNT = itertools.count(1)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        nth = next(COUNT)
        if SLOW_EVERY and nth % SLOW_EVERY == 0:
            time.sleep(1.5)
        self.send_response(500 if ERROR_EVERY and nth % ERROR_EVERY == 0 else 200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


def load(host: str) -> None:
    while True:
        try:
            conn = http.client.HTTPConnection(host, 8080, timeout=5)
            conn.request("GET", "/orders")
            conn.getresponse().read()
            conn.close()
        except OSError as exc:
            print(exc, flush=True)
        time.sleep(0.2)


if sys.argv[1] == "load":
    load(sys.argv[2])
else:
    ThreadingHTTPServer(("", 8080), Handler).serve_forever()
