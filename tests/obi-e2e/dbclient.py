"""The e2e's database client: one PostgreSQL connection, opened once.

It prepares a statement once and then only executes it, as most drivers do after
a few calls, and sends a query that fails every fifth time. The protocol is
written out because OBI's view depends on exactly these messages, which a driver
would choose by itself.
"""
import itertools
import os
import socket
import struct
import sys
import time


def message(kind: bytes, body: bytes) -> bytes:
    return kind + struct.pack("!i", len(body) + 4) + body


def prepare(name: bytes, query: bytes) -> bytes:
    return message(b"P", name + b"\0" + query + b"\0" + struct.pack("!h", 0))


def execute(name: bytes) -> bytes:
    return (message(b"B", b"\0" + name + b"\0" + struct.pack("!hhh", 0, 0, 0))
            + message(b"E", b"\0" + struct.pack("!i", 0)) + message(b"S", b""))


def answer(stream) -> set[bytes]:
    """The message types up to ReadyForQuery; an ErrorResponse is b"E"."""
    kinds = set()
    while b"Z" not in kinds:
        kind, size = struct.unpack("!ci", stream.read(5))
        stream.read(size - 4)
        kinds.add(kind)
    return kinds


def main(host: str) -> None:
    # OBI has to see the connection open to know its statements.
    time.sleep(int(os.environ.get("CONNECT_AFTER", "0")))
    while True:
        try:
            conn = socket.create_connection((host, 5432), timeout=10)
            break
        except OSError as exc:  # the database is still starting
            print(exc, flush=True)
            time.sleep(1)
    stream = conn.makefile("rb")
    startup = struct.pack("!i", 196608) + b"user\0postgres\0\0"
    conn.sendall(struct.pack("!i", len(startup) + 4) + startup)
    answer(stream)
    conn.sendall(prepare(b"s1", b"SELECT relname FROM pg_class LIMIT 1") + message(b"S", b""))
    answer(stream)
    print("connected", flush=True)
    for i in itertools.count():
        conn.sendall(execute(b"s1"))
        if b"D" not in answer(stream):
            sys.exit("the prepared statement returned no row")
        if i % 5 == 0:
            conn.sendall(prepare(b"", b"SELECT id FROM missing_table") + execute(b""))
            if b"E" not in answer(stream):
                sys.exit("the query on a missing table did not fail")
        time.sleep(0.2)


if __name__ == "__main__":
    main(sys.argv[1])
