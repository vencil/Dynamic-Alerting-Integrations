"""The --json document goes to stdout in one write, and all of it (#4208).

``run()`` printed a Report's document with ``print(text)``: the document and
its newline were two writes (the newline held to the last flush, or a write
of its own when unbuffered). A reader that left between them (``| head``)
made the same run 0 or 2 by timing alone. Now the two go together, so a
reader that leaves once the bytes are in the pipe is never seen (0), and
one that leaves while the write is still going is (2) — the size decides,
not the timing.

The second write had been doing a job when stdout is unbuffered: a write
cut short takes part of the bytes and raises nothing, and the text layer
over a raw stream drops the rest silently; only the newline's write then
met EPIPE. One write must not lose that: the rest is written until it is
taken or fails (``_write_document``).
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import _lib_exitcodes  # noqa: E402  (scripts/tools on sys.path via conftest)

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "scripts" / "tools"
LINE = "ERROR: cannot write to stdout:"
# Under a Linux pipe's 64 KiB, over the text layer's 8 KiB chunk (which
# writes a longer text past its own buffer). Over a pipe, 3.13's stdout
# buffers 8 KiB and 3.14's 128 KiB, so only on 3.13 did `print(text)`'s
# newline wait for the last flush: there the [buffered] rc-0 case is what
# a revert fails; on 3.14 the in-process one-write test is.
PIPE_FITS = 30_000
PIPE_OVERFLOWS = 300_000  # over a pipe's capacity and 3.14's 128 KiB buffer

_ENV = {k: v for k, v in os.environ.items() if k != "PYTHONUNBUFFERED"}
_BUFFERING = {"buffered": _ENV, "unbuffered": dict(_ENV, PYTHONUNBUFFERED="1")}


class _Raw(io.RawIOBase):
    """A raw stream that records each write; takes at most *take* bytes a
    write (a write cut short), and after *fail_after* writes raises
    BrokenPipeError (the reader left). *none* returns None (would block)."""

    def __init__(self, take=None, fail_after=None, none=False):
        self.take, self.fail_after, self.none = take, fail_after, none
        self.writes: list[bytes] = []

    def writable(self):
        return True

    def write(self, b):
        if self.none:
            self.writes.append(b"")
            if len(self.writes) > 3:  # a loop on None would never end: fail instead
                raise AssertionError("asked again after taking nothing")
            return None
        if self.fail_after is not None and len(self.writes) >= self.fail_after:
            raise BrokenPipeError(32, "Broken pipe")
        data = bytes(b)[: self.take] if self.take else bytes(b)
        self.writes.append(data)
        return len(data)


def _stdout(raw: io.RawIOBase, buffered: bool) -> io.TextIOWrapper:
    under = io.BufferedWriter(raw, buffer_size=8192) if buffered else raw
    return io.TextIOWrapper(under, encoding="utf-8", errors="strict", newline="\n",
                            write_through=not buffered)


def test_a_buffered_stdout_gets_the_document_and_its_newline_in_one_write(monkeypatch):
    raw = _Raw()
    out = _stdout(raw, buffered=True)
    monkeypatch.setattr(sys, "stdout", out)
    doc = {"x": "y" * PIPE_FITS}
    assert _lib_exitcodes.emit_result(_lib_exitcodes.Report(doc)) == 0
    out.flush()
    assert len(raw.writes) == 1, [len(w) for w in raw.writes]
    assert raw.writes[0].endswith(b"}\n") and json.loads(raw.writes[0]) == doc


def test_an_unbuffered_stdout_gets_the_rest_of_a_write_cut_short():
    raw = _Raw(take=1000)
    out = _stdout(raw, buffered=False)
    text = "é" + "z" * 4999 + "\n"
    old, sys.stdout = sys.stdout, out
    try:
        _lib_exitcodes._write_document(text)
    finally:
        sys.stdout = old
    assert b"".join(raw.writes) == text.encode("utf-8")
    assert len(raw.writes) == 6  # 5002 bytes, 1000 a write


def test_an_unbuffered_stdout_whose_reader_left_part_way_raises():
    raw = _Raw(take=1000, fail_after=1)
    out = _stdout(raw, buffered=False)
    old, sys.stdout = sys.stdout, out
    try:
        with pytest.raises(BrokenPipeError):
            _lib_exitcodes._write_document("z" * 5000 + "\n")
    finally:
        sys.stdout = old
    assert [len(w) for w in raw.writes] == [1000]


def test_a_raw_stdout_that_takes_nothing_is_an_error_not_a_loop():
    out = _stdout(_Raw(none=True), buffered=False)
    old, sys.stdout = sys.stdout, out
    try:
        with pytest.raises(BlockingIOError):
            _lib_exitcodes._write_document("z\n")
    finally:
        sys.stdout = old


@pytest.mark.parametrize("buffered", [True, False], ids=["buffered", "unbuffered"])
def test_the_document_is_lf_where_stdout_would_write_crlf(monkeypatch, buffered):
    """CPython's stdout on Windows translates to CRLF; the document is LF
    on both paths — the bytes past the text layer are the ones it writes."""
    raw = _Raw()
    under = io.BufferedWriter(raw, buffer_size=8192) if buffered else raw
    out = io.TextIOWrapper(under, encoding="ascii", errors="backslashreplace",
                           newline="\r\n", write_through=not buffered)
    monkeypatch.setattr(sys, "stdout", out)
    _lib_exitcodes._write_document("{\n\"é\"\n}\n")
    out.flush()
    assert b"".join(raw.writes) == b'{\n"\\xe9"\n}\n'


@pytest.mark.parametrize("encoding", ["utf-16", "utf-8-sig"])
def test_an_encoding_with_a_bom_keeps_the_text_layers_state(monkeypatch, encoding):
    """An encode here — or a reconfigure — would open with a BOM the stream
    already wrote: the bytes are the ones the stream writes by itself."""
    def stream():
        raw = _Raw()
        return raw, io.TextIOWrapper(raw, encoding=encoding, newline="\n",
                                     write_through=True)
    twin_raw, twin = stream()
    twin.write("a")
    twin.write("b\n")
    raw, out = stream()
    monkeypatch.setattr(sys, "stdout", out)
    out.write("a")
    _lib_exitcodes._write_document("b\n")
    assert b"".join(raw.writes) == b"".join(twin_raw.writes)


@pytest.mark.parametrize("encoding", ["utf-16", "utf-8-sig"])
def test_an_unbuffered_stdout_with_a_bom_still_meets_a_reader_that_left(monkeypatch, encoding):
    """Its text layer drops the rest of a write cut short, so the newline
    stays a write of its own and meets the reader's absence."""
    raw = _Raw(take=1000, fail_after=1)
    out = io.TextIOWrapper(raw, encoding=encoding, newline="\n", write_through=True)
    monkeypatch.setattr(sys, "stdout", out)
    with pytest.raises(BrokenPipeError):
        _lib_exitcodes._write_document("z" * 5000 + "\n")
    assert [len(w) for w in raw.writes] == [1000]


def _pipe_holds(fd: int, n: int) -> bool:
    """Whether the pipe at *fd* holds *n* bytes: a user at
    ``pipe-user-pages-soft`` gets two-page pipes (pipe(7))."""
    if not sys.platform.startswith("linux"):
        return True
    import fcntl
    return fcntl.fcntl(fd, fcntl.F_GETPIPE_SZ) >= n


def _run_with_reader_leaving(n: int, env: dict[str, str], tmp_path: Path, *, fits=False):
    """(rc, stderr) of a tool returning a Report of about *n* bytes, whose
    reader takes one byte and leaves (``| head -c1``). With *fits*, skip
    where the pipe could not hold the document."""
    script = tmp_path / "report.py"
    script.write_text(
        f"import sys\nsys.path.insert(0, {str(TOOLS_DIR)!r})\nimport _lib_exitcodes\n"
        f"_lib_exitcodes.run(lambda: _lib_exitcodes.Report({{'x': 'y' * {n}}}))\n",
        encoding="utf-8")
    r, w = os.pipe()
    if fits and not _pipe_holds(w, n + 20):
        os.close(r)
        os.close(w)
        pytest.skip(f"this pipe holds less than {n} bytes")
    try:
        p = subprocess.Popen([sys.executable, str(script)], stdout=w,
                             stderr=subprocess.PIPE, env=env)
    finally:
        os.close(w)
    try:
        assert os.read(r, 1) == b"{"
    finally:
        os.close(r)
    _, err = p.communicate(timeout=120)
    return p.returncode, err.decode("utf-8", "replace")


@pytest.mark.parametrize("buffering", sorted(_BUFFERING))
@pytest.mark.real_crash_exit_code
def test_a_reader_leaving_after_a_document_the_pipe_held_is_rc_0(tmp_path, buffering):
    """The whole document was in the pipe before the reader read a byte:
    nothing failed, every time (it was 0 or 2 by timing)."""
    for _ in range(5):
        rc, err = _run_with_reader_leaving(PIPE_FITS, _BUFFERING[buffering], tmp_path,
                                           fits=True)
        assert rc == 0 and LINE not in err, f"{buffering}: rc={rc}\n{err[-400:]}"


@pytest.mark.parametrize("buffering", sorted(_BUFFERING))
@pytest.mark.real_crash_exit_code
def test_a_reader_leaving_during_the_write_is_rc_2(tmp_path, buffering):
    """The pipe could not hold the document, so the write was still going
    when the reader left: 2 with the stdout line — unbuffered too, where a
    write cut short raises nothing and the rest must still be written."""
    rc, err = _run_with_reader_leaving(PIPE_OVERFLOWS, _BUFFERING[buffering], tmp_path)
    assert rc == 2 and err.count(LINE) == 1, f"{buffering}: rc={rc}\n{err[-400:]}"
