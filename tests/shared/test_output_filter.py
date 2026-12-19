"""The output filter `_lib_compat` installs on stdout and stderr (#4626).

Every write of a tool goes through one text-layer filter: C0 (but TAB and
LF), DEL and C1 print as `?`; under GitHub Actions a line the runner would
read as a workflow command is not one. Each case runs a fresh interpreter,
because the filter is installed at import on the interpreter's own streams
(pytest's capture is a stream it leaves alone).

What a tool prints against a hostile Prometheus, per recipe and in both
output modes, is tests/shared/test_transport_errors_guard.py's.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from _gha_runner import legacy_commands, runner_commands  # noqa: E402  (tests/shared on sys.path)
from _tree import repo_files  # noqa: E402
from _pysource import parse_py

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "scripts" / "tools"

#: Code points no output may carry once filtered.
UNPRINTABLE = {chr(c) for c in (*range(0x20), *range(0x7f, 0xa0))} - {"\t", "\n"}

HOSTILE = (
    "ok 中文一 ✓\n"                       # CJK: continuation bytes 0x80–0x9F
    "bad\x1b]0;PWNED\x07\x1b[2J\x9b2J\x7f\r\n"
    "::error::forged\n"
    "  　::add-mask::x\n"              # Unicode white space first
    "a ##[error]legacy\n"
)


def _run(code: str, *, gha: bool, encoding: str = "utf-8") -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
    if gha:
        env["GITHUB_ACTIONS"] = "true"
    env["PYTHONIOENCODING"] = encoding
    prelude = f"import sys; sys.path.insert(0, {str(TOOLS)!r})\n"
    return subprocess.run([sys.executable, "-c", prelude + code], capture_output=True,
                          env=env, timeout=60, check=False)


def _clean(text: str) -> None:
    assert not UNPRINTABLE & set(text), repr(text)
    assert runner_commands(text) == [], repr(text)
    assert legacy_commands(text) == [], repr(text)


@pytest.mark.parametrize("first", ["_lib_compat", "_lib_exitcodes"])
@pytest.mark.parametrize("chunk", [1, 3, 10_000])
def test_no_control_and_no_command_reaches_either_stream(first, chunk):
    """Written a character at a time, three at a time, or whole; to stdout
    and to stderr; whichever carrier lib is imported first."""
    proc = _run(
        f"import {first}, _lib_exitcodes\n"
        f"h = {HOSTILE!r}\n"
        f"for s in (sys.stdout, sys.stderr):\n"
        f"    for i in range(0, len(h), {chunk}): s.write(h[i:i + {chunk}])\n",
        gha=True)
    assert proc.returncode == 0, proc.stderr
    for raw in (proc.stdout, proc.stderr):
        text = raw.decode("utf-8")
        _clean(text)
        assert "ok 中文一 ✓" in text


def test_outside_github_actions_only_controls_are_replaced():
    proc = _run(f"import _lib_compat\nprint({HOSTILE!r}, end='')", gha=False)
    text = proc.stdout.decode("utf-8")
    assert not UNPRINTABLE & set(text)
    assert "​" not in text
    assert "::error::forged" in text  # a plain line where nothing parses it


def test_workflow_command_is_the_one_way_past_it():
    proc = _run(
        "import _lib_compat\n"
        "sys.stdout.write('mid-line')\n"
        "_lib_compat.workflow_command('error', 'one\\n::warning::two', title='t')\n"
        "_lib_compat.workflow_command('notice', 'n', file=sys.stderr)\n",
        gha=True)
    out, err = proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")
    assert runner_commands(out) == [("error", {"title": "t"}, "one\n::warning::two")]
    assert out.startswith("mid-line\n")  # put on a line of its own
    assert runner_commands(err) == [("notice", {}, "n")]


def test_a_workflow_command_carries_no_control_either():
    """The one write past the neutralizing: its controls still print as `?`."""
    proc = _run("import _lib_compat\n"
                "_lib_compat.workflow_command('error', 'peer \\x1b]0;PWNED\\x07\\x9b2J',"
                " title='\\x1b[31m')\n", gha=True)
    out = proc.stdout.decode("utf-8")
    assert not UNPRINTABLE & set(out), repr(out)
    assert runner_commands(out) == [("error", {"title": "?[31m"}, "peer ?]0;PWNED??2J")]


def test_a_json_document_is_not_rewritten():
    """`--json`: what the filter would act on is escaped as JSON escapes it, so
    the document parses to the value the tool handed, filtered or not, and
    the bytes printed are the encoder's."""
    value = "a\x85b\x7fc ##[error]x\n::warning::y \x1b[2J"
    proc = _run(
        "import json, _lib_exitcodes as e\n"
        f"t = e.encode_json({{'v': {value!r}}})\n"
        "e._write_document(t + '\\n')\n"
        "sys.stderr.write(t)\n", gha=True)
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout.decode("utf-8")
    assert out == proc.stderr.decode("utf-8") + "\n"  # nothing rewritten
    assert json.loads(out) == {"v": value}
    _clean(out)


def test_bytes_from_elsewhere_come_back_as_they_came():
    """write_output_bytes() reads another process's bytes as UTF-8 whatever
    the console's code page: cp950 maps two byte pairs to one character, so
    decoding with it would rewrite them."""
    data = "瀲 虢\u0321 ok\n".encode("utf-8")
    proc = _run(f"import _lib_compat\n_lib_compat.write_output_bytes({data!r})\n",
                gha=False, encoding="cp950")
    assert proc.stdout == data


def test_a_document_bytes_write_is_not_filtered():
    data = "target\tconf.d\t##[x\x85\n".encode("utf-8")
    proc = _run(f"import _lib_compat\n_lib_compat.write_document_bytes({data!r})\n",
                gha=True)
    assert proc.stdout == data


@pytest.mark.parametrize("platform, newline", [("win32", None), ("linux", "\n")])
def test_the_streams_keep_the_interpreters_newline(platform, newline):
    """The interpreter's own stdout translates LF to CRLF on Windows and
    nothing elsewhere (CPython create_stdio): the filtered one is made with
    the same ``newline``. (Only the choice: the translation itself is the
    TextIOWrapper's, built per platform, and is seen only on Windows.)"""
    proc = _run(
        f"sys.platform = {platform!r}\n"
        "import _lib_compat as c\n"
        "kept = (sys.stdout, sys.stderr)\n"  # alive: they share the buffers
        "out, err = c._REPLACED_STREAMS\n"  # the interpreter's own, put back
        "sys.stdout = sys.__stdout__ = out; sys.stderr = sys.__stderr__ = err\n"
        "made = []\ninit = c.FilteredTextIO.__init__\n"
        "def spy(self, *a, **kw):\n    made.append(kw.get('newline'))\n"
        "    init(self, *a, **kw)\n"
        "c.FilteredTextIO.__init__ = spy\nc.install_output_filter()\n"
        "print(repr(made))\n", gha=False)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.decode().strip() == repr([newline, newline])


def test_the_streams_stay_what_the_tools_rely_on():
    """Lossy stderr (#3599) kept under the filter; `__stdout__`/`__stderr__`
    the same objects; the interpreter's encoding and errors kept."""
    proc = _run(
        "import _lib_compat, _lib_exitcodes as e\n"
        "assert e._lossy_raw() is not None\n"
        "assert sys.stdout is sys.__stdout__ and sys.stderr is sys.__stderr__\n"
        "assert sys.stdout._da_filtered and sys.stderr._da_filtered\n"
        "print(sys.stdout.encoding, sys.stdout.errors)\n",
        gha=True, encoding="cp950")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.decode().split() == ["cp950", "backslashreplace"]


def test_a_legacy_console_encoding_is_filtered_as_text():
    """cp950 encodes U+009B as a single byte 0x9B: filtered as text, it
    never gets there; CJK the console can encode passes."""
    proc = _run(f"import _lib_compat\nprint({'中文' + chr(0x9b) + '[2J'!r})", gha=False,
                encoding="cp950")
    assert proc.stdout == "中文?[2J\n".encode("cp950")


def test_writes_past_the_text_layer_go_through_it():
    proc = _run(
        "import _lib_compat, _lib_exitcodes as e\n"
        f"e._write_document({HOSTILE!r})\n"
        f"_lib_compat.write_output_bytes({HOSTILE!r}.encode('utf-8', 'surrogateescape') + b'\\xff\\n')\n",
        gha=True)
    assert proc.returncode == 0, proc.stderr
    _clean(proc.stdout.decode("utf-8", "replace").replace("�", ""))
    assert proc.stdout.endswith(b"\xff\n")  # a byte that does not decode passes as it came


#: A child that writes HOSTILE to its fd 1 and 2 as bytes, then ends at 3.
_HOSTILE_CHILD = (f"import os\nh = {HOSTILE!r}.encode('utf-8')\n"
                  "os.write(1, h); os.write(2, h)\nraise SystemExit(3)\n")


def test_a_relayed_childs_output_is_filtered():
    """#4626: a child run by relay_child writes through the filter on both
    streams, and its exit status is the call's."""
    proc = _run(
        "import _lib_compat\n"
        f"rc = _lib_compat.relay_child([sys.executable, '-c', {_HOSTILE_CHILD!r}])\n"
        "print('rc', rc)\n",
        gha=True)
    assert proc.returncode == 0, proc.stderr
    for raw in (proc.stdout, proc.stderr):
        text = raw.decode("utf-8")
        _clean(text)
        assert "ok 中文一 ✓" in text
    assert proc.stdout.decode("utf-8").endswith("rc 3\n")


def test_an_inherited_childs_output_is_not():
    """The hazard relay_child is for: the same child, inheriting fd 1 and 2."""
    proc = _run(
        "import _lib_compat, subprocess\n"
        f"subprocess.run([sys.executable, '-c', {_HOSTILE_CHILD!r}])\n",
        gha=True)
    assert "\x1b" in proc.stdout.decode("utf-8")
    assert ("error", {}, "forged") in runner_commands(proc.stdout.decode("utf-8"))


def test_a_character_cut_between_two_reads_is_judged_whole():
    """U+009B (CSI) is two bytes in UTF-8. Read a byte at a time, each half
    alone does not decode — passed as it came, the halves would meet on the
    terminal as CSI."""
    child = "import os\nfor b in 'a\\u009bb\\u4e2d\\n'.encode('utf-8'): os.write(1, bytes([b]))\n"
    proc = _run(
        "import _lib_compat\n"
        "_lib_compat._RELAY_CHUNK = 1\n"
        f"_lib_compat.relay_child([sys.executable, '-c', {child!r}])\n",
        gha=False)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "a?b中\n".encode()


def test_a_failed_write_ends_the_child_and_is_raised(tmp_path):
    """stdout's reader gone: the child's next write fails, as it would have
    on the stream it once inherited (it does not run on to its end, nor
    block on a full pipe), and the failure is the tool's own write failure
    (_lib_exitcodes)."""
    done = tmp_path / "child-ran-to-the-end"
    # SIGPIPE as a Go binary (and most programs) has it: the write that
    # finds no reader ends the child. Python ignores it at start-up and
    # would raise, printing a traceback of its own.
    child = ("import signal, sys\nsignal.signal(signal.SIGPIPE, signal.SIG_DFL)\n"
             "for _ in range(200): sys.stdout.write('x' * 65536)\n"
             f"open({str(done)!r}, 'w').close()\n")
    code = (f"import sys; sys.path.insert(0, {str(TOOLS)!r})\n"
            "import _lib_compat, _lib_exitcodes\n"
            f"_lib_exitcodes.run(lambda: _lib_compat.relay_child([sys.executable, '-c', {child!r}]))\n")
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    proc.stdout.read(1)
    proc.stdout.close()  # the reader leaves, as `| head -c 1` does
    try:
        stderr = proc.stderr.read()
        rc = proc.wait(timeout=60)
    finally:
        proc.kill()
    assert rc == 2, (rc, stderr)
    assert b"cannot write to stdout" in stderr, stderr
    assert b"Traceback" not in stderr, stderr
    assert not done.exists()


# ── Gate: nothing writes to the interpreter's streams past the text layer

_STREAMS = {"stdout", "stderr", "__stdout__", "__stderr__"}
#: The modules that own the text layer and route their byte writes through it.
_OWNERS = {"scripts/tools/_lib_compat.py", "scripts/tools/_lib_exitcodes.py"}


def stream_buffer_uses(source: str) -> list[int]:
    """Lines reading ``sys.<stream>.buffer`` (a write there skips the filter)."""
    return sorted(
        node.lineno for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Attribute) and node.attr == "buffer"
        and isinstance(node.value, ast.Attribute) and node.value.attr in _STREAMS
        and isinstance(node.value.value, ast.Name) and node.value.value.id == "sys")


def test_the_scanner_sees_a_planted_buffer_write():
    assert stream_buffer_uses(
        "import sys\nsys.stdout.buffer.write(b'x')\nb = sys.__stderr__.buffer\n"
        "# sys.stdout.buffer in a comment\nx = io.TextIOWrapper(f.buffer)\n") == [2, 3]


def test_no_write_past_the_filter():
    offenders = []
    for path in repo_files(".py"):  # an ignored scratch file is not a source
        parts = path.relative_to(REPO).parts
        rel = path.relative_to(REPO).as_posix()
        if (parts[0] not in ("scripts", "components") or "tests" in parts
                or path.name.startswith("test_") or rel in _OWNERS):
            continue
        lines = stream_buffer_uses(path.read_text(encoding="utf-8"))
        if lines:
            offenders.append(f"{rel}:{','.join(map(str, lines))}")
    assert not offenders, (
        "a write to sys.stdout/sys.stderr's buffer skips the output filter (#4626); "
        "use _lib_compat.write_output_bytes:\n  " + "\n  ".join(offenders))


#: The tools that write a document a program reads past the filter
#: (write_document_bytes), each refusing what its document cannot carry.
DOCUMENT_WRITERS = {"scripts/ops/guard_defaults_scopes.py"}


def test_the_unfiltered_writers_are_the_listed_ones():
    found = set()
    for path in repo_files(".py"):
        rel = path.relative_to(REPO).as_posix()
        if not rel.startswith(("scripts/", "components/")) or rel in _OWNERS:
            continue
        tree = parse_py(path)
        if any(isinstance(n, ast.Attribute) and n.attr == "write_document_bytes"
               for n in ast.walk(tree)):
            found.add(rel)
    assert found == DOCUMENT_WRITERS, (
        "write_document_bytes() skips the output filter (#4626): only for a "
        "document a program reads, whose writer refuses what it cannot carry")
