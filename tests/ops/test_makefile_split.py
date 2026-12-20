"""The root Makefile and the make/*.mk files it includes (#5021 PR-6b).

The targets live in `make/*.mk`, pulled in by an `include` with an explicit
list of names in the root Makefile. What is pinned:

- every tracked `make/*.mk` is a file make reads, and every file make reads
  besides the root Makefile is a tracked `make/*.mk`: a file put in make/ and
  left out of the list is dead text that reads like live targets, and a file
  the list names that git does not track works only on the machine that has it;
- no target gets its recipe twice: make keeps the LAST one, says so only as a
  warning on stderr, and exits 0, so a target copied into a second file would
  silently run the other file's recipe;
- `make help` prints one row per `##` target, never a file name: grep prefixes
  each match with its file once it is handed more than one file, and awk then
  splits that row in the wrong place.

The files are make's own answer (`_lib_makefile.sources`, MAKEFILE_LIST), not
a parse of the `include` line here.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import _lib_makefile as lm

REPO = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("make") is None,
    reason="needs GNU make to say which files it reads")

#: make's words when a second recipe for a target replaces the first.
_OVERRIDE = re.compile(r"warning: (?:overriding|ignoring old) recipe for target '([^']+)'")


def _tracked_mk() -> set[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--", "make/"], cwd=REPO,
                         capture_output=True, check=True, timeout=60).stdout
    return {p for p in out.decode("utf-8").split("\0") if p}


def _read_by_make() -> list[str]:
    return [p.relative_to(REPO).as_posix() for p in lm.sources(REPO)]


def _make(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["make", "--no-print-directory", *args], cwd=REPO,
                          env=lm._make_env(), capture_output=True, text=True,
                          encoding="utf-8", timeout=120, check=False)


def test_every_tracked_mk_file_is_included() -> None:
    tracked = _tracked_mk()
    assert tracked, "git tracks no file under make/: the split is gone or the query saw nothing"
    not_read = sorted(tracked - set(_read_by_make()))
    assert not not_read, (
        f"tracked under make/ but not read by make: {not_read}. Add each to the "
        "`include` list in the root Makefile (its place in the list is its place in "
        "`make help`), or delete it.")


def test_every_included_file_is_a_tracked_mk_file() -> None:
    read = _read_by_make()
    assert read[0] == lm.MAKEFILE, read
    stray = [p for p in read[1:] if p not in _tracked_mk()]
    assert not stray, (
        f"make reads {stray}, which is not a tracked make/*.mk file: a checkout "
        "without it reads a different Makefile (or fails), and the guards over "
        "make/ do not look at it.")
    assert all(re.fullmatch(r"make/[^/]+\.mk", p) for p in read[1:]), read


def test_no_target_has_its_recipe_defined_twice() -> None:
    proc = _make("-n", "help")
    assert proc.returncode == 0, proc.stderr
    twice = sorted(set(_OVERRIDE.findall(proc.stderr)))
    assert not twice, (
        f"targets with a recipe in more than one place (make keeps the last one "
        f"and only warns): {twice}\n{proc.stderr}")


def test_the_override_warning_is_what_make_prints(tmp_path: Path) -> None:
    """The pattern above matches make's own warning: a stale pattern would
    keep the check green whatever make said."""
    (tmp_path / "make").mkdir()
    (tmp_path / "Makefile").write_text("include make/a.mk make/b.mk\n", encoding="utf-8")
    (tmp_path / "make" / "a.mk").write_text("t:\n\t@echo a\n", encoding="utf-8")
    (tmp_path / "make" / "b.mk").write_text("t:\n\t@echo b\n", encoding="utf-8")
    proc = subprocess.run(["make", "-n", "t"], cwd=tmp_path, env=lm._make_env(),
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=60, check=False)
    assert proc.returncode == 0
    assert _OVERRIDE.findall(proc.stderr) == ["t", "t"], proc.stderr


def test_help_prints_every_documented_target_without_a_file_name() -> None:
    proc = _make("help")
    assert proc.returncode == 0, proc.stderr
    rows = proc.stdout.splitlines()
    row = re.compile(r"^  \x1b\[36m(\S+)\s*\x1b\[0m \S")
    bad = [r for r in rows if not row.match(r)]
    assert not bad, f"rows of `make help` not in its `  <target> <text>` shape: {bad[:5]}"
    names = [row.match(r).group(1) for r in rows]
    assert not [n for n in names if n.endswith(".mk") or "Makefile" in n], names
    # A target from the root file, one from an included file, a generated one.
    assert {"help", "pr-preflight", "pre-tag", "da-guard-build"} <= set(names)
    # `help` is the root file's only row and comes after the included files'.
    documented = [n for n in names if not n.endswith("-build")]
    assert documented[-1] == "help", documented[-3:]
