"""The root Makefile and the make/*.mk files it includes (#5021 PR-6b).

The targets live in `make/*.mk`, pulled in by an `include` with an explicit
list of names in the root Makefile. What is pinned:

- every tracked `make/*.mk` is a file make reads, and every file make reads
  besides the root Makefile is a tracked `make/*.mk` (or a tracked
  `toolchain/<tool>.env` pin file, which sets variables only): a file put in make/ and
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


def _tracked_pins() -> "set[str]":
    out = subprocess.run(["git", "ls-files", "toolchain/*.env"], cwd=REPO, capture_output=True,
                         text=True, encoding="utf-8", check=True, timeout=30).stdout
    return set(out.split())


def test_every_included_file_is_a_tracked_mk_file() -> None:
    """Besides make/*.mk, make may read a tracked toolchain/<tool>.env: a pin
    file holds only KEY=value lines (tests/shared/test_toolchain_single_source.py
    pins the format), so it adds variables and never a target (#5052)."""
    read = _read_by_make()
    assert read[0] == lm.MAKEFILE, read
    rest = [p for p in read[1:] if p not in _tracked_pins()]
    stray = [p for p in rest if p not in _tracked_mk()]
    assert not stray, (
        f"make reads {stray}, which is not a tracked make/*.mk file: a checkout "
        "without it reads a different Makefile (or fails), and the guards over "
        "make/ do not look at it.")
    assert all(re.fullmatch(r"make/[^/]+\.mk", p) for p in rest), read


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


#: Variables a caller sets from outside (environment or command line); every
#: other variable a makefile reads must be defined by the time it is read.
_SET_FROM_OUTSIDE = {"DA_GUARD_BINARY", "DA_CRDECODE_BINARY", "DA_READ_BINARY"}
_UNDEFINED = re.compile(r"^(\S+?):(\d+): warning: undefined variable '([^']+)'$", re.MULTILINE)


def _undefined_reads(stderr: str) -> list[tuple[str, str, str]]:
    return [(f, ln, v) for f, ln, v in _UNDEFINED.findall(stderr) if v not in _SET_FROM_OUTSIDE]


def test_no_variable_is_read_before_an_included_file_defines_it() -> None:
    """The include order is part of the Makefile's meaning: `make/go-binaries.mk`
    defines `DA_*_PREREQ` with `:=`, and rule lines in later files expand them
    as they are read. Moved later in the list (or the list sorted), those rules
    silently lose their `*-build` prerequisites and make still exits 0; this
    warning is the only trace of it."""
    proc = _make("--warn-undefined-variables", "-n", "help")
    assert proc.returncode == 0, proc.stderr
    early = _undefined_reads(proc.stderr)
    assert not early, (
        "variables read before any makefile defines them (an include moved ahead "
        "of the file that defines them?): "
        + ", ".join(f"{f}:{ln} {v}" for f, ln, v in early))


def test_the_undefined_warning_is_what_make_prints(tmp_path: Path) -> None:
    """A stale pattern would keep the order check green whatever make said."""
    (tmp_path / "make").mkdir()
    (tmp_path / "Makefile").write_text("include make/use.mk make/def.mk\n", encoding="utf-8")
    (tmp_path / "make" / "use.mk").write_text("t: $(PREREQ)\n\t@:\n", encoding="utf-8")
    (tmp_path / "make" / "def.mk").write_text("PREREQ := x\nx:\n\t@:\n", encoding="utf-8")
    proc = subprocess.run(["make", "--warn-undefined-variables", "-n", "t"], cwd=tmp_path,
                          env=lm._make_env(), capture_output=True, text=True,
                          encoding="utf-8", timeout=60, check=False)
    assert proc.returncode == 0, proc.stderr
    assert _undefined_reads(proc.stderr) == [("make/use.mk", "1", "PREREQ")], proc.stderr


#: A rule line that `make help` lists: `<target>: … ## <text>`.
_DOCUMENTED = re.compile(r"^([A-Za-z0-9_.-]+):.*?## \S")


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
    assert {"help", "pr-preflight", "version-check", "da-guard-build"} <= set(names)
    # `help` is the root file's only row and comes after the included files'.
    documented = [n for n in names if not n.endswith("-build")]
    assert documented[-1] == "help", documented[-3:]
    # Every `## ` line of every file make reads has its row, once.
    written = [m.group(1) for sl in lm.lines(REPO) if (m := _DOCUMENTED.match(sl.text))]
    missing = sorted(set(written) - set(names))
    assert not missing, f"documented with `## ` but not in `make help`: {missing}"
    twice = sorted({n for n in names if names.count(n) > 1})
    assert not twice, f"rows printed more than once by `make help`: {twice}"


def test_no_makefile_reads_shellstatus() -> None:
    """macOS ships GNU make 3.81; `.SHELLSTATUS` came in 4.2. There it is
    empty, so a check against 0 takes every success for a failure."""
    used = [f"{p.relative_to(REPO)}:{n}" for p in lm.sources(REPO)
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
            if "SHELLSTATUS" in line.split("#")[0]]
    assert not used, f"test the output of $(shell …) instead: {used}"
