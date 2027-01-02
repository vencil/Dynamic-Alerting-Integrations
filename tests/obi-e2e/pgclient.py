"""connectivity.py's database client: calls PostgreSQL and serves its own count
of what worked on :9100/metrics. That count is the truth OBI is compared with.

  short     a connection per call, gives up after 3 s
  pool      one connection kept open, gives up after 3 s
  patient   one connection kept open, gives up after 10 s (pgjdbc's default)
  nolimit   one connection kept open, no timeout of its own
"""
import socket
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from dbclient import answer, message

TIMEOUT = {"short": 3, "pool": 3, "patient": 10, "nolimit": None}
CALLS = {"ok": 0, "error": 0}


class Metrics(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write("".join(
            f'app_db_calls_total{{result="{k}"}} {v}\n' for k, v in CALLS.items()).encode())


def connect(host: str, port: int, timeout: "int | None") -> socket.socket:
    conn = socket.create_connection((host, port), timeout=timeout)
    startup = struct.pack("!i", 196608) + b"user\0postgres\0\0"
    conn.sendall(struct.pack("!i", len(startup) + 4) + startup)
    answer(conn.makefile("rb"))
    return conn


def main(mode: str, host: str, port: int) -> None:
    conn = None
    while True:
        try:
            conn = conn or connect(host, port, TIMEOUT[mode])
            conn.sendall(message(b"Q", b"SELECT 1\0"))
            if b"D" not in answer(conn.makefile("rb")):
                raise OSError("no row")
            CALLS["ok"] += 1
            if mode == "short":
                conn.close()
                conn = None
        except (OSError, struct.error) as exc:  # struct.error: the server closed
            CALLS["error"] += 1
            print(time.strftime("%H:%M:%S"), repr(exc), flush=True)
            if conn:
                conn.close()
            conn = None
        time.sleep(0.5)


if __name__ == "__main__":
    threading.Thread(target=HTTPServer(("", 9100), Metrics).serve_forever, daemon=True).start()
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]))
