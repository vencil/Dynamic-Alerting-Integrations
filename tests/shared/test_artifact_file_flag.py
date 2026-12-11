"""A flag that names a file replaced whole refuses ``-`` at parse time (#3107 ③a).

``_lib_io.write_repo_artifact`` replaces its file atomically, so the file is
never a stream: ``-`` (standard output for an operator output flag) names
nothing it can write. ``_lib_validation.artifact_file_type`` is the argparse
``type=`` that refuses it — rc 2, argparse's ``argument <flag>: ...`` line.
Devices, FIFOs and fd 1's file are not decidable from the string; the write
(``check_repo_artifact``) refuses those.

⚠️ The list is the flags that declare it, written out (as in
``test_output_dir_flag``). Every one must be an ``artifact`` file row of the
write gate; the other artifact row (``state-reconcile --manifest-path``) does not
declare it yet, and this file holds it to nothing.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

import pytest

import _lib_validation
from test_output_path_write_failure import ROWS, TOOLS_DIR, Ctx

#: (tool, flag) — the same strings as the rows of the write gate.
ARTIFACT_FILE_FLAGS = [
    ("dx/compile_custom_alerts.py", "--out"),  # #3982, owner 2026-11-18
    ("dx/generate_tenant_metadata.py", "--output"),  # #3982, owner 2026-11-18
    ("ops/state_reconcile.py", "--manifest-path"),  # #3107 ④, owner 2026-11-15
    ("ops/generate_alertmanager_routes.py", "-o/--output"),
    ("lint/trufflehog_to_sarif.py", "--output"),  # #3981, owner 2026-11-28
]

REFUSAL = "'-' is standard output, and this flag names a file that is replaced whole"


def test_dash_is_refused_and_nothing_else_is_judged():
    kind = _lib_validation.artifact_file_type()
    with pytest.raises(argparse.ArgumentTypeError) as ei:
        kind("-")
    assert REFUSAL in str(ei.value)
    for value in ("out.yml", "./-", "--", " ", "/dev/null", "/dev/stdout", "a/-"):
        assert kind(value) == value


def test_an_empty_value_is_refused():
    """An unset variable (`-o "$OUT"`): it names no file, and generate-routes
    reads a falsy -o as "not given" — it printed to stdout and exited 0."""
    with pytest.raises(argparse.ArgumentTypeError, match="an empty value names no file"):
        _lib_validation.artifact_file_type()("")


def test_a_trailing_separator_is_refused_before_the_tools_own_type():
    """`new.yml/` names a directory (#4047). `Path` drops the separator, so
    it is judged on the string, before *then* runs."""
    for kind in (_lib_validation.artifact_file_type(),
                 _lib_validation.artifact_file_type(then=Path)):
        with pytest.raises(argparse.ArgumentTypeError,
                           match="ends in a path separator"):
            kind("new.yml/")
    assert _lib_validation.artifact_file_type(then=Path)("new.yml") == Path("new.yml")


def test_the_tools_own_type_runs_after_it():
    kind = _lib_validation.artifact_file_type(then=Path)
    assert kind("x.yml") == Path("x.yml")
    # `Path("./-")` is `Path("-")`, which the artifact entry refuses as
    # standard output: the way out the refusal names keeps its file (#3982).
    assert kind("./-") == Path(os.path.abspath("-"))
    with pytest.raises(argparse.ArgumentTypeError) as ei:
        kind("-")
    assert REFUSAL in str(ei.value)


def test_argparse_names_the_flag_and_exits_2(capsys):
    parser = argparse.ArgumentParser(prog="t")
    parser.add_argument("-o", "--output", type=_lib_validation.artifact_file_type())
    assert parser.parse_args([]).output is None
    assert parser.parse_args(["-o", "x"]).output == "x"
    with pytest.raises(SystemExit) as ei:
        parser.parse_args(["-o", "-"])
    assert ei.value.code == 2
    assert f"t: error: argument -o/--output: {REFUSAL}" in capsys.readouterr().err


def test_every_listed_flag_is_an_artifact_file_row_of_the_write_gate():
    rows = {(r.tool, r.flag): r for r in ROWS}
    for key in ARTIFACT_FILE_FLAGS:
        assert key in rows and rows[key].kind == "file" and rows[key].cls == "artifact", key


@pytest.mark.parametrize("tool,flag", ARTIFACT_FILE_FLAGS,
                         ids=[Path(t).stem for t, _f in ARTIFACT_FILE_FLAGS])
def test_an_artifact_flag_given_dash_is_refused_at_parse_time(tool, flag, tmp_path):
    row = next(r for r in ROWS if (r.tool, r.flag) == (tool, flag))
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    argv = row.build(Ctx(tmp_path, "http://127.0.0.1:1"), Path("-"))
    assert "-" in argv, argv
    proc = subprocess.run(
        [sys.executable, str(TOOLS_DIR / tool), *argv],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, cwd=cwd,
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    assert proc.returncode == 2, proc.stderr[-800:]
    assert f"error: argument {flag}: {REFUSAL}" in proc.stderr, proc.stderr[-800:]
    assert "Traceback" not in proc.stderr
    assert proc.stdout == ""
    assert list(cwd.iterdir()) == [], "the run made something in the working directory"


@pytest.mark.parametrize("tool,flag", ARTIFACT_FILE_FLAGS,
                         ids=[Path(t).stem for t, _f in ARTIFACT_FILE_FLAGS])
def test_an_artifact_flag_given_an_empty_value_is_refused_at_parse_time(tool, flag, tmp_path):
    """`--output "$UNSET"`: a tool that reads a falsy value as "not given"
    printed to stdout at rc 0 and left the file a pipeline meant to update."""
    row = next(r for r in ROWS if (r.tool, r.flag) == (tool, flag))
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    marker = tmp_path / "@OUT@"
    argv = ["" if a == str(marker) else a
            for a in row.build(Ctx(tmp_path, "http://127.0.0.1:1"), marker)]
    assert "" in argv, argv
    proc = subprocess.run(
        [sys.executable, str(TOOLS_DIR / tool), *argv],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, cwd=cwd,
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    assert proc.returncode == 2, proc.stderr[-800:]
    assert f"error: argument {flag}: an empty value names no file" in proc.stderr, \
        proc.stderr[-800:]
    assert proc.stdout == ""
    assert list(cwd.iterdir()) == []


@pytest.mark.parametrize("tool,flag", ARTIFACT_FILE_FLAGS,
                         ids=[Path(t).stem for t, _f in ARTIFACT_FILE_FLAGS])
def test_an_artifact_flag_given_a_trailing_separator_is_refused(tool, flag, tmp_path):
    """`--manifest-path new.yml/` (#4047): a directory, not a file. With a
    `then=Path` the separator was dropped and the run wrote `new.yml`."""
    row = next(r for r in ROWS if (r.tool, r.flag) == (tool, flag))
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    target = tmp_path / "new.yml"
    argv = [str(target) + os.sep if a == str(target) else a
            for a in row.build(Ctx(tmp_path, "http://127.0.0.1:1"), target)]
    assert str(target) + os.sep in argv, argv
    proc = subprocess.run(
        [sys.executable, str(TOOLS_DIR / tool), *argv],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, cwd=cwd,
        env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    assert proc.returncode == 2, proc.stderr[-800:]
    assert f"error: argument {flag}: " in proc.stderr, proc.stderr[-800:]
    assert "ends in a path separator" in proc.stderr, proc.stderr[-800:]
    assert not target.exists(), "the run wrote the file the separator was dropped from"
    assert list(cwd.iterdir()) == []


@pytest.mark.parametrize("tool,flag", ARTIFACT_FILE_FLAGS,
                         ids=[Path(t).stem for t, _f in ARTIFACT_FILE_FLAGS])
def test_dot_dash_is_a_file_called_dash(tool, flag, tmp_path):
    """The way out the refusal of `-` names: `./-` writes a file called `-`
    (a `then=Path` collapsed it to `-`, which the entry refused, #3982)."""
    row = next(r for r in ROWS if (r.tool, r.flag) == (tool, flag))
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    marker = tmp_path / "@OUT@"
    ctx = Ctx(tmp_path, "http://127.0.0.1:1")
    argv = ["./-" if a == str(marker) else a for a in row.build(ctx, marker)]
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    if row.env is not None:  # a row's fake executable on PATH
        if os.name == "nt":  # as the write gate's `_run`: a POSIX launcher
            pytest.skip(f"{row.id}: its fake executable is a POSIX launcher")
        env.update(row.env(ctx))
    proc = subprocess.run(
        [sys.executable, str(TOOLS_DIR / tool), *argv],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, cwd=cwd, env=env)
    assert proc.returncode == 0, proc.stderr[-800:]
    assert [p.name for p in cwd.iterdir()] == ["-"]
    assert (cwd / "-").stat().st_size > 0
