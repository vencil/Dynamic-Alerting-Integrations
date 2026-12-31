"""The e2e's uninstrumented application: `serve` answers HTTP, `load` calls it.

ERROR_RATE is the share of requests `serve` answers with 500.
"""
import http.client
import os
import random
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ERROR_RATE = float(os.environ.get("ERROR_RATE", "0"))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(500 if random.random() < ERROR_RATE else 200)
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
