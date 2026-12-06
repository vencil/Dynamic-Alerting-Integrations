"""#4325：每個寫入失敗都說它在目標上留下了什麼。

``OutputWriteError.previous_kept`` 是唯一的來源，訊息尾端由它決定：
True →「(the file is unchanged)」、False →「(the file may now be empty or
incomplete)」、None → 不說（不是一般檔案，或無從得知）。原本只有空間不足
（``OutputNoSpaceError``）才說，EFBIG、EIO、EACCES 都不說。

兩個入口各自得到這個事實：
- ``write_repo_artifact``（``_lib_atomic_write``）由走到哪條路得知；
- ``write_operator_output``（``O_TRUNC`` 開檔，失敗時清空）在失敗後量
  目標，與開檔前比對（``_lib_output._left_as_it_was``）。

每一格都同時量磁碟上真正剩下的東西，訊息必須與它一致。檔案大小限制
（``RLIMIT_FSIZE``）只設在子行程。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from _tree import REPO_ROOT

resource = pytest.importorskip("resource")

_CHILD = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
from _lib_output import write_operator_output, write_repo_artifact, OutputWriteError
entry, path, append = sys.argv[2], sys.argv[3], sys.argv[4] == "1"
try:
    if entry == "operator":
        write_operator_output(path, "x" * 8192, flag="-o", append=append)
    else:
        write_repo_artifact(path, "x" * 8192, flag="-o")
    print(json.dumps({"error": None}))
except OutputWriteError as e:
    print(json.dumps({"error": str(e), "kept": e.previous_kept}))
"""

KEPT = " (the file is unchanged)"
CHANGED = " (the file may now be empty or incomplete)"


def _limit() -> None:
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024, 1024))


def _run(entry: str, path: str, append: bool = False) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COV_CORE_", "COVERAGE_"))}
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD, str(REPO_ROOT / "scripts" / "tools"), entry, path,
         "1" if append else "0"],
        capture_output=True, encoding="utf-8", timeout=60, preexec_fn=_limit, env=env)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _content(path) -> "str | None":
    return path.read_text(encoding="utf-8") if path.is_file() else None


@pytest.mark.parametrize("entry", ["operator", "artifact"])
def test_an_existing_file_cut_off_by_a_size_limit(entry, tmp_path) -> None:
    target = tmp_path / "out.txt"
    target.write_text("old\n", encoding="utf-8")
    got = _run(entry, str(target))
    left = _content(target)
    if entry == "artifact":
        # Atomic: the new bytes went to a scratch file; the old file stays.
        assert left == "old\n" and got["kept"] is True and got["error"].endswith(KEPT), got
    else:
        # O_TRUNC: emptied, and the message says so.
        assert left == "" and got["kept"] is False and got["error"].endswith(CHANGED), got
    assert "File too large" in got["error"]


@pytest.mark.parametrize("entry", ["operator", "artifact"])
def test_a_new_file_cut_off_by_a_size_limit(entry, tmp_path) -> None:
    target = tmp_path / "new.txt"
    got = _run(entry, str(target))
    left = _content(target)
    if entry == "artifact":
        assert left is None and got["kept"] is True and got["error"].endswith(KEPT), got
    else:
        # The open created it; the failed write emptied it: it is there now.
        assert left == "" and got["kept"] is False and got["error"].endswith(CHANGED), got


def test_an_append_cut_off_by_a_size_limit(tmp_path) -> None:
    target = tmp_path / "log.txt"
    target.write_text("old\n", encoding="utf-8")
    got = _run("operator", str(target), append=True)
    assert _content(target) != "old\n" and got["kept"] is False, (got, _content(target))
    assert got["error"].endswith(CHANGED)


@pytest.mark.parametrize("entry", ["operator", "artifact"])
def test_a_directory_that_is_not_there(entry, tmp_path) -> None:
    target = tmp_path / "absent" / "out.txt"
    got = _run(entry, str(target))
    assert not target.parent.exists()
    assert got["kept"] is True and got["error"].endswith(KEPT), got


@pytest.mark.parametrize("entry", ["operator", "artifact"])
def test_a_directory_at_the_path_says_nothing_about_a_file(entry, tmp_path) -> None:
    target = tmp_path / "dir"
    target.mkdir()
    got = _run(entry, str(target))
    assert got["kept"] is None, got
    assert not got["error"].endswith((KEPT, CHANGED)), got


def test_a_fifo_with_no_reader_says_nothing_about_a_file(tmp_path) -> None:
    if not hasattr(os, "mkfifo"):
        pytest.skip("no FIFOs on this platform")
    target = tmp_path / "fifo"
    os.mkfifo(target)
    got = _run("operator", str(target))
    assert got["kept"] is None and not got["error"].endswith((KEPT, CHANGED)), got


def test_the_state_is_one_suffix_of_the_one_message() -> None:
    import _lib_output
    from _lib_atomic_write import OutputNoSpaceError
    cause = OSError(5, "Input/output error")
    plain = _lib_output.OutputWriteError("p", cause, flag="-o")
    assert str(plain) == "cannot write p: Input/output error (errno 5) — check the value given to -o"
    for kept, tail in ((True, KEPT), (False, CHANGED)):
        assert str(_lib_output.OutputWriteError("p", cause, flag="-o", previous_kept=kept)) == (
            str(plain) + tail)
        nospace = OutputNoSpaceError("p", OSError(28, "No space left on device"), flag="-o",
                                     previous_kept=kept)
        assert str(nospace).endswith("free space and re-run" + tail), str(nospace)


def test_left_as_it_was_compares_what_is_there_now(tmp_path) -> None:
    from _lib_output import _left_as_it_was
    f = tmp_path / "f"
    assert _left_as_it_was(str(f), None) is True           # absent, still absent
    f.write_text("a", encoding="utf-8")
    assert _left_as_it_was(str(f), None) is False          # created
    pre = os.stat(f)
    assert _left_as_it_was(str(f), pre) is True            # the same file, untouched
    f.write_text("ab", encoding="utf-8")
    assert _left_as_it_was(str(f), pre) is False           # its content changed
    pre = os.stat(f)
    f.unlink()
    assert _left_as_it_was(str(f), pre) is False           # there before, gone now
    d = tmp_path / "d"
    d.mkdir()
    assert _left_as_it_was(str(d), os.stat(d)) is None     # no regular file


# Review of #4325: refusals before any byte is written, a path that cannot
# be resolved, and a target that is no regular file.

@pytest.mark.parametrize("entry", ["operator", "artifact"])
def test_a_path_that_cannot_be_resolved_is_unchanged(entry, tmp_path) -> None:
    """ENOTDIR (a component that is a file) resolves no further, as EACCES on
    an unsearchable directory does: the open fails the same way."""
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    got = _run(entry, str(blocker / "out.txt"))
    assert "Not a directory" in got["error"]
    assert got["kept"] is True and got["error"].endswith(KEPT), got
    assert blocker.read_text(encoding="utf-8") == "x"


def test_a_batch_refusal_before_writing_says_the_file_is_unchanged(tmp_path, monkeypatch) -> None:
    import _lib_output
    target = tmp_path / "out.txt"
    target.write_text("old\n", encoding="utf-8")
    real_access = os.access
    monkeypatch.setattr(_lib_output.os, "access",
                        lambda p, m, *a, **k: False if os.fspath(p) == str(target)
                        else real_access(p, m, *a, **k))
    with pytest.raises(_lib_output.OutputWriteError) as info:
        _lib_output.write_repo_artifacts([(str(target), "new\n")], flag="-o")
    assert "not writable by this process" in str(info.value)
    assert info.value.previous_kept is True and str(info.value).endswith(KEPT)
    assert target.read_text(encoding="utf-8") == "old\n"


def test_a_directory_written_in_place_says_nothing_about_a_file(tmp_path) -> None:
    from _lib_atomic_write import atomic_write_text
    from _lib_output import OutputWriteError
    d = tmp_path / "d"
    d.mkdir()
    with pytest.raises(OutputWriteError) as info:
        atomic_write_text(d, "x", flag="--out")
    assert info.value.previous_kept is None, str(info.value)
    assert not str(info.value).endswith((KEPT, CHANGED))


# Second review of #4325: a target that is this process's standard error,
# a mode callable that fails, the runtime entry, and a chmod that fails after
# an in-place write.

_STDERR_CHILD = r"""
import sys
sys.path.insert(0, sys.argv[1])
from _lib_output import write_repo_artifact, OutputWriteError
try:
    write_repo_artifact(sys.argv[2], "new\n", flag="-o")
except OutputWriteError as e:
    sys.stdout.write(repr(e.previous_kept))
    sys.stderr.write(f"ERROR: {e}\n")
"""


def test_a_target_that_is_standard_error_says_nothing_about_the_file(tmp_path) -> None:
    """The message itself lands in that file: "unchanged" would be false
    the moment it is printed."""
    target = tmp_path / "f"
    target.write_text("old\n", encoding="utf-8")
    with open(target, "a", encoding="utf-8") as err:
        proc = subprocess.run(
            [sys.executable, "-c", _STDERR_CHILD, str(REPO_ROOT / "scripts" / "tools"), str(target)],
            stdout=subprocess.PIPE, stderr=err, encoding="utf-8", timeout=60)
    assert proc.stdout == "None", proc.stdout
    written = target.read_text(encoding="utf-8")
    assert "is this process's standard stream" in written, written
    assert not written.rstrip("\n").endswith((KEPT, CHANGED)), written


def test_a_mode_that_cannot_be_read_says_the_file_is_unchanged(tmp_path) -> None:
    import _lib_output
    target = tmp_path / "a"
    target.write_text("old\n", encoding="utf-8")

    def gone(path):
        raise FileNotFoundError(2, "No such file or directory", str(path))

    with pytest.raises(_lib_output.OutputWriteError) as info:
        _lib_output.write_repo_artifacts([(str(target), "new\n", gone)], flag="-o")
    assert info.value.previous_kept is True and str(info.value).endswith(KEPT)
    assert target.read_text(encoding="utf-8") == "old\n"


_RUNTIME_CHILD = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from _lib_output import write_runtime_file, OutputWriteError
try:
    write_runtime_file(sys.argv[2], b"x" * 8192, flag="--state")
    print(json.dumps({"error": None}))
except OutputWriteError as e:
    print(json.dumps({"error": str(e), "kept": e.previous_kept}))
"""


def test_a_runtime_file_cut_off_by_a_size_limit_may_be_incomplete(tmp_path) -> None:
    target = tmp_path / "rt"
    target.write_text("old\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COV_CORE_", "COVERAGE_"))}
    proc = subprocess.run(
        [sys.executable, "-c", _RUNTIME_CHILD, str(REPO_ROOT / "scripts" / "tools"), str(target)],
        capture_output=True, encoding="utf-8", timeout=60, preexec_fn=_limit, env=env)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    assert got["kept"] is False and got["error"].endswith(CHANGED), got
    assert target.read_bytes() != b"old\n"


def test_a_chmod_that_fails_after_an_in_place_write_says_nothing(tmp_path, monkeypatch) -> None:
    """A hard-linked file is rewritten in place; the content is in, only its
    mode is not: neither "unchanged" nor "empty or incomplete"."""
    import errno as _errno
    import _lib_atomic_write
    from _lib_output import OutputWriteError
    target = tmp_path / "a"
    target.write_text("old\n", encoding="utf-8")
    os.link(target, tmp_path / "other-name")
    real_chmod = os.chmod

    def chmod(path, mode, *a, **k):
        if os.fspath(path) == str(target):
            raise OSError(_errno.EIO, "Input/output error")
        return real_chmod(path, mode, *a, **k)

    monkeypatch.setattr(_lib_atomic_write.os, "chmod", chmod)
    with pytest.raises(OutputWriteError) as info:
        _lib_atomic_write.atomic_write_text(target, "new\n", flag="--out")
    assert target.read_text(encoding="utf-8") == "new\n"   # it was the in-place path
    assert info.value.previous_kept is None, str(info.value)
    assert not str(info.value).endswith((KEPT, CHANGED))


# CodeRabbit on #4587: standard output is no file left as it was either (what
# the tool prints lands in it); only stdin is. And the measurement of the
# operator entry says nothing about a directory or an output stream.

_STREAM_CHILD = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
from _lib_output import write_repo_artifact, OutputWriteError, _left_as_it_was
target, how, out = sys.argv[2], sys.argv[3], int(sys.argv[4])
if how == "left":
    os.write(out, repr(_left_as_it_was(target, os.stat(target))).encode())
    raise SystemExit(0)
try:
    write_repo_artifact(target, "new\n", flag="-o")
    os.write(out, b"written")
except OutputWriteError as e:
    os.write(out, repr(e.previous_kept).encode())
"""


def _stream_run(target, how: str, stdin=None, stdout=None, stderr=None) -> str:
    r, w = os.pipe()
    try:
        subprocess.run(
            [sys.executable, "-c", _STREAM_CHILD, str(REPO_ROOT / "scripts" / "tools"), str(target), how, str(w)],
            pass_fds=(w,), timeout=60, stdin=stdin, stdout=stdout, stderr=stderr)
    finally:
        os.close(w)
    with os.fdopen(r, "rb") as fh:
        return fh.read().decode()


@pytest.mark.parametrize("stream", ["stdout", "stdin"])
def test_a_standard_stream_target_is_unchanged_only_when_it_is_stdin(stream, tmp_path) -> None:
    target = tmp_path / "f"
    target.write_text("old\n", encoding="utf-8")
    mode = "a" if stream == "stdout" else "r"
    with open(target, mode, encoding="utf-8") as fh:
        got = _stream_run(target, "write", **{stream: fh, "stderr": subprocess.DEVNULL})
    assert got == ("None" if stream == "stdout" else "True"), got


def test_left_as_it_was_says_nothing_about_a_file_that_is_standard_error(tmp_path) -> None:
    target = tmp_path / "f"
    target.write_text("old\n", encoding="utf-8")
    with open(target, "a", encoding="utf-8") as err:
        assert _stream_run(target, "left", stderr=err) == "None"
    assert _stream_run(target, "left", stderr=subprocess.DEVNULL) == "True"


def test_left_as_it_was_says_nothing_about_a_directory_made_meanwhile(tmp_path) -> None:
    from _lib_output import _left_as_it_was
    d = tmp_path / "d"
    d.mkdir()
    assert _left_as_it_was(str(d), None) is None
