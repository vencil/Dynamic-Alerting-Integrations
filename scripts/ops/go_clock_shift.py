#!/usr/bin/env python3
"""go_clock_shift.py — a copy of a Go toolchain whose time.Now() runs ahead.

#4458. A test that compares against a fixed moment while the code under test
reads the real clock passes today and fails once the calendar walks past a
date written in a fixture (an `expires:` in the config, say). Nothing in a
normal test run moves the clock, so such a time bomb is invisible until the
day it goes off. This tool builds the toolchain the weekly clock-shift run
(.github/workflows/weekly-clock-shift.yaml) tests with: the same Go, except
that `time.Now()` returns a moment in the future.

    patch   copy GOROOT to COPY — a new temporary directory this tool makes
            (under $TMPDIR; the path is printed as `goroot=<COPY>`) — then
            edit COPY/src/time/time.go: inside
            `func Now() Time`, right after the line
                sec, nsec, mono := runtimeNow()
            insert `sec += timeShiftSeconds`, and append
            `const timeShiftSeconds = <N>` to the file. Only the wall-clock
            seconds move; the monotonic reading does not, so durations and
            timers behave as before.
    probe   build and run a three-line program with COPY's `go` and check that
            the `time.Now()` it prints is the real time plus the shift written
            in COPY's time.go (within --tolerance seconds), and that it is NOT
            the real time. This is what proves the edit took effect: an edit
            in the wrong place, a build that picked another GOROOT, or a Go
            release that reads the clock some other way would all leave the
            clock where it was.
    verify-env  check the environment the tests will run in, not the one
            `probe` builds for itself: the `go` first on PATH is COPY/bin/go,
            that `go` names COPY as its GOROOT even with GOROOT unset (so it
            is the copy's own binary, not another `go` told to use COPY), and
            GOTOOLCHAIN is `local` both in the environment and in `go env`.

TARGET (patch) is `+<N>d` (N days ahead) or `YYYY-MM-DD` (that day, 00:00 UTC,
reached at the moment `patch` runs). It must lie more than 2 x MAX_TOLERANCE_S
in the future (a smaller shift could not be told from an unshifted clock by
`probe`), and no later than LATEST_TARGET (see the limits below).

    cleanup  delete the temporary directory `patch` made for COPY. Refuses
            (exit 2, deleting nothing) anything `patch` did not make: COPY
            must be `<dir>/goroot` with `<dir>` named `goroot-shifted-*`
            directly under $TMPDIR, and COPY's time.go must carry a shift.

Each `patch` leaves a full toolchain copy (about 240 MB for Go 1.26). The
workflow runs `cleanup` in a step that always runs; locally, run it when done.
A build with the copy also fills the build cache (about 2 GB for da-read):
its entries never match an unshifted build, and `go` trims entries unused for
five days, so they are left to that.

Use the copy with GOTOOLCHAIN=local and COPY/bin first on PATH (or GOROOT=COPY):
without GOTOOLCHAIN=local a module's go.mod may make `go` switch to a
downloaded toolchain that carries no shift.

⛔ Fail-closed on the shape of time.go: `patch` refuses (exit 1) unless the
file has exactly one `func Now() Time {`, its body holds the anchor line
exactly once, and nothing was inserted before. A Go release that rewrites
Now() must stop the weekly run, never let it test with an unshifted clock.

Known limits (the workflow header repeats them): file modification times come
from the kernel and stay real, so a check that compares an mtime with
time.Now() sees a file written decades ago; timestamps that non-Go
processes produce (git commit times, helm, Python) are real too; and a
target past 2083 breaks net/http/httptest's built-in certificate (it expires
in 2084), so `patch` refuses one after LATEST_TARGET. (Past March 2157 the
seconds no longer fit Now()'s monotonic encoding and Go 1.26 returns a Time
without a monotonic reading — it does not break, but durations would then
follow the shifted wall clock.)

Exit codes (scripts/tools/_lib_exitcodes.py): 0 done / the clock is shifted;
1 time.go does not have the expected shape (patch), the clock is not where
the shift says (probe), or the tests would not run with the copy
(verify-env); 2 the invocation or the environment is wrong (a GOROOT
without src/time/time.go, a TARGET too near or too far, a
--tolerance above MAX_TOLERANCE_S, a cleanup path `patch` did not make).
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# #3579: the run() exit (_lib_exitcodes, with _lib_compat) lives in scripts/tools/.
sys.path.append(os.path.join(os.path.dirname(os.path.realpath(__file__)), os.pardir, "tools"))

import _lib_exitcodes  # noqa: E402

EXIT_OK, EXIT_VIOLATION = 0, 1

TIME_GO = Path("src", "time", "time.go")
# `patch` makes its copy under a directory of this name, and `cleanup` deletes
# only such a directory.
SCRATCH_PREFIX = "goroot-shifted-"
SHIFT_CONST = "timeShiftSeconds"
ANCHOR = "sec, nsec, mono := runtimeNow()"
FUNC_NOW = re.compile(r"^func Now\(\) Time \{$", re.MULTILINE)
FUNC_END = re.compile(r"^\}$", re.MULTILINE)
CONST_LINE = re.compile(rf"^const {SHIFT_CONST} = (-?\d+)$", re.MULTILINE)
INSERTED = f"sec += {SHIFT_CONST} // go_clock_shift.py (#4458)"

DAYS = re.compile(r"^\+(\d+)d$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# `go run` compiles the probe first; a cold build cache with a patched time
# package rebuilds the standard library it imports.
GO_RUN_TIMEOUT_S = 900
DEFAULT_TOLERANCE_S = 300
# A shift must exceed twice the largest tolerance `probe` accepts, so that
# "within tolerance of real + shift" and "within tolerance of real" can never
# both hold: otherwise an unshifted clock would pass the probe.
MAX_TOLERANCE_S = 3600
MIN_SHIFT_S = 2 * MAX_TOLERANCE_S
# net/http/httptest's built-in certificate expires in January 2084; every
# TLS test fails after that, which says nothing about this repo's code.
LATEST_TARGET = dt.datetime(2083, 12, 31, 23, 59, 59, tzinfo=dt.timezone.utc)

PROBE_MAIN = """package main

import (
\t"fmt"
\t"time"
)

func main() {
\tnow := time.Now()
\tfmt.Println(now.Unix(), now.UTC().Format(time.RFC3339))
}
"""


class ShapeError(Exception):
    """time.go is not shaped the way the edit expects."""


def shift_seconds(target: str, now: float) -> int:
    """Seconds to add to the wall clock so that, at *now*, it reads *target*."""
    m = DAYS.match(target)
    if m:
        shift = int(m.group(1)) * 86400
    elif DATE.match(target):
        try:
            day = dt.datetime.strptime(target, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
        except ValueError as exc:
            raise _lib_exitcodes.CallerError(f"TARGET {target!r}: {exc}") from None
        shift = int(day.timestamp() - now)
    else:
        raise _lib_exitcodes.CallerError(
            f"TARGET {target!r}: expected `+<N>d` or `YYYY-MM-DD`")
    if shift <= MIN_SHIFT_S:
        raise _lib_exitcodes.CallerError(
            f"TARGET {target!r} is not far enough in the future (shift {shift} s; "
            f"needs more than {MIN_SHIFT_S} s so the probe can tell it from the real clock)")
    if now + shift > LATEST_TARGET.timestamp():
        raise _lib_exitcodes.CallerError(
            f"TARGET {target!r} is after {LATEST_TARGET:%Y-%m-%d}: net/http/httptest's "
            "built-in certificate expires in 2084, so every TLS test would fail for "
            "a reason unrelated to this repo")
    return shift


def patch_source(text: str, shift: int) -> str:
    """*text* (time.go) with the shift inserted; ShapeError when the shape is off."""
    if SHIFT_CONST in text:
        raise ShapeError(f"{SHIFT_CONST} is already in time.go — this GOROOT was patched before")
    heads = list(FUNC_NOW.finditer(text))
    if len(heads) != 1:
        raise ShapeError(f"expected one `func Now() Time {{` line, found {len(heads)}")
    start = heads[0].end()
    end = FUNC_END.search(text, start)
    if end is None:
        raise ShapeError("`func Now() Time {` has no closing `}` line")
    body = text[start:end.start()]
    lines = body.split("\n")
    hits = [i for i, line in enumerate(lines) if line.strip() == ANCHOR]
    if len(hits) != 1:
        raise ShapeError(
            f"expected the line `{ANCHOR}` once inside Now(), found {len(hits)} — "
            "Go changed how Now() reads the clock; update this tool before trusting "
            "a shifted run")
    anchor = lines[hits[0]]
    indent = anchor[: len(anchor) - len(anchor.lstrip())]
    lines.insert(hits[0] + 1, indent + INSERTED)
    patched = text[:start] + "\n".join(lines) + text[end.start():]
    if not patched.endswith("\n"):
        patched += "\n"
    return patched + f"\n// Added by scripts/ops/go_clock_shift.py (#4458).\nconst {SHIFT_CONST} = {shift}\n"


def read_shift(goroot: Path) -> int:
    """The shift a patched GOROOT carries; ShapeError when it is not patched."""
    path = goroot / TIME_GO
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise _lib_exitcodes.CallerError(f"cannot read {path}: {exc.strerror}") from None
    consts = CONST_LINE.findall(text)
    if len(consts) != 1 or INSERTED not in text:
        raise ShapeError(f"{path} does not carry one shift (const lines: {consts}, "
                         f"inserted line present: {INSERTED in text})")
    return int(consts[0])


def _go_binary(goroot: Path) -> Path:
    go = goroot / "bin" / "go"
    if not go.is_file():
        raise _lib_exitcodes.CallerError(f"{goroot} has no bin/go")
    return go


def cmd_patch(args: argparse.Namespace) -> int:
    src = Path(args.goroot)
    if not (src / TIME_GO).is_file():
        raise _lib_exitcodes.CallerError(f"{src} has no {TIME_GO.as_posix()}: not a GOROOT")
    _go_binary(src)
    shift = shift_seconds(args.target, time.time())
    try:
        patched = patch_source((src / TIME_GO).read_text(encoding="utf-8"), shift)
    except ShapeError as exc:
        print(f"ERROR: {src / TIME_GO}: {exc}", file=sys.stderr)
        return EXIT_VIOLATION
    # The copy is scratch: a temporary directory made here, never a path a
    # caller names, so nothing of the caller's can be overwritten.
    out = Path(tempfile.mkdtemp(prefix=SCRATCH_PREFIX)) / "goroot"
    shutil.copytree(src, out, symlinks=True)
    dest = out / TIME_GO
    # A GOROOT from the module cache is read-only; the copy keeps its modes.
    os.chmod(dest, stat.S_IMODE(os.stat(dest).st_mode) | stat.S_IWUSR)
    dest.write_text(patched, encoding="utf-8", newline="\n")
    shifted = dt.datetime.fromtimestamp(time.time() + shift, tz=dt.timezone.utc)
    print(f"shift_seconds={shift}")
    print(f"shifted_now={shifted.strftime('%Y-%m-%dT%H:%M:%SZ')}")
    print(f"goroot={out}")
    return EXIT_OK


def _tolerance(value: int) -> int:
    if not 0 < value <= MAX_TOLERANCE_S:
        raise _lib_exitcodes.CallerError(
            f"--tolerance {value}: must be 1..{MAX_TOLERANCE_S} s (a wider window could "
            "take an unshifted clock for a shifted one)")
    return value


def cmd_probe(args: argparse.Namespace) -> int:
    goroot = Path(args.goroot)
    tolerance = _tolerance(args.tolerance)
    go = _go_binary(goroot)
    try:
        shift = read_shift(goroot)
    except ShapeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_VIOLATION
    if shift <= 2 * tolerance:
        print(f"ERROR: the shift in {goroot / TIME_GO} is {shift} s, not more than twice the "
              f"tolerance ({tolerance} s): a shifted clock cannot be told from the real one",
              file=sys.stderr)
        return EXIT_VIOLATION
    env = dict(os.environ, GOTOOLCHAIN="local", GOROOT=str(goroot), GOFLAGS="", GOWORK="off")
    with tempfile.TemporaryDirectory(prefix="clock-shift-probe-") as tmp:
        Path(tmp, "go.mod").write_text("module clockshiftprobe\n\ngo 1.21\n", encoding="utf-8",
                                       newline="\n")
        Path(tmp, "main.go").write_text(PROBE_MAIN, encoding="utf-8", newline="\n")
        try:
            proc = subprocess.run([str(go), "run", "."], cwd=tmp, env=env, capture_output=True,
                                  text=True, encoding="utf-8", timeout=GO_RUN_TIMEOUT_S, check=False)
        except subprocess.TimeoutExpired:
            print(f"ERROR: `go run` of the probe took over {GO_RUN_TIMEOUT_S} s", file=sys.stderr)
            return EXIT_VIOLATION
        real = time.time()
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        print(f"ERROR: the probe did not build or run with {go} (rc {proc.returncode})",
              file=sys.stderr)
        return EXIT_VIOLATION
    fields = proc.stdout.split()
    if len(fields) != 2 or not re.fullmatch(r"-?\d+", fields[0]):
        print(f"ERROR: unexpected probe output {proc.stdout!r}", file=sys.stderr)
        return EXIT_VIOLATION
    seen = int(fields[0])
    want = int(real) + shift
    print(f"probe time.Now()={fields[1]} unix={seen}; expected unix~{want} "
          f"(real {int(real)} + shift {shift}); tolerance {tolerance} s")
    # The second test is defence in depth: with shift > 2 * tolerance (checked
    # above) a reading within tolerance of real + shift can never also be
    # within tolerance of the real clock, so it only matters if that check
    # is ever loosened. No test can turn red on it alone (#4558 review).
    if abs(seen - want) > tolerance or abs(seen - int(real)) <= tolerance:
        print(f"ERROR: time.Now() is {seen - int(real)} s from the real clock, not {shift} s: "
              "the shift is not in effect", file=sys.stderr)
        return EXIT_VIOLATION
    return EXIT_OK


def _go_env(go: str, key: str, env: dict) -> str:
    proc = subprocess.run([go, "env", key], env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=120, check=False)
    if proc.returncode != 0:
        raise _lib_exitcodes.CallerError(
            f"`{go} env {key}` failed (rc {proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout.strip()


def cmd_verify_env(args: argparse.Namespace) -> int:
    """The tests run `go` from PATH with this process's environment: check that."""
    goroot = Path(args.goroot)
    want_go = _go_binary(goroot)
    problems = []
    found = shutil.which("go")
    if found is None or os.path.realpath(found) != os.path.realpath(want_go):
        problems.append(f"the `go` first on PATH is {found}, not {want_go}")
    else:
        # GOROOT unset: `go env GOROOT` then reports where the binary itself
        # lives. With GOROOT set it only echoes the variable back, which says
        # nothing about which binary runs.
        bare = {k: v for k, v in os.environ.items() if k != "GOROOT"}
        own = _go_env(found, "GOROOT", bare)
        if os.path.realpath(own) != os.path.realpath(goroot):
            problems.append(f"{found} reports GOROOT {own} with GOROOT unset, not {goroot}")
        set_root = os.environ.get("GOROOT")
        if set_root is not None and os.path.realpath(set_root) != os.path.realpath(goroot):
            problems.append(f"GOROOT is set to {set_root}, not {goroot}")
        effective = _go_env(found, "GOTOOLCHAIN", dict(os.environ))
        if effective != "local":
            problems.append(f"`go env GOTOOLCHAIN` is {effective!r}, not 'local': a module's "
                            "go.mod could switch to a downloaded toolchain without the shift")
    if os.environ.get("GOTOOLCHAIN") != "local":
        problems.append(f"GOTOOLCHAIN is {os.environ.get('GOTOOLCHAIN')!r} in the environment, "
                        "not 'local'")
    for line in problems:
        print(f"ERROR: {line}", file=sys.stderr)
    if problems:
        return EXIT_VIOLATION
    print(f"go on PATH is {want_go}; GOROOT {goroot}; GOTOOLCHAIN=local")
    return EXIT_OK


def cmd_cleanup(args: argparse.Namespace) -> int:
    """Delete what `patch` made, and only that."""
    copy = Path(args.goroot)
    scratch = copy.parent
    tmp = Path(tempfile.gettempdir())
    if copy.is_symlink() or scratch.is_symlink() or copy.name != "goroot" \
            or not scratch.name.startswith(SCRATCH_PREFIX) \
            or os.path.realpath(scratch.parent) != os.path.realpath(tmp):
        raise _lib_exitcodes.CallerError(
            f"{copy} is not a copy `patch` made: expected {tmp}/{SCRATCH_PREFIX}*/goroot")
    try:
        read_shift(copy)
    except ShapeError as exc:
        raise _lib_exitcodes.CallerError(f"{copy} is not a patched copy: {exc}") from None
    # A GOROOT from the module cache is read-only and the copy kept its
    # modes: a directory needs u+w for its entries to be removed.
    for dirpath, dirnames, _files in os.walk(scratch):
        for d in [dirpath, *(os.path.join(dirpath, n) for n in dirnames)]:
            if not os.path.islink(d):
                os.chmod(d, stat.S_IMODE(os.lstat(d).st_mode) | stat.S_IRWXU)
    shutil.rmtree(scratch)
    print(f"removed {scratch}")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="go_clock_shift.py",
        description="Copy a Go toolchain and move its time.Now() into the future (#4458).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Exit codes: 0 done; 1 time.go has an unexpected shape / the clock "
               "is not shifted / go on PATH is not the copy; 2 bad invocation or environment.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("patch", help="copy GOROOT to a new temporary directory and shift "
                       "the copy's time.Now(); prints goroot=<copy>")
    p.add_argument("--goroot", required=True, help="the toolchain to copy (`go env GOROOT`)")
    p.add_argument("--target", required=True,
                   help="`+<N>d` or `YYYY-MM-DD` (00:00 UTC): what time.Now() reads right after the patch")
    p.set_defaults(func=cmd_patch)
    q = sub.add_parser("probe", help="check that a patched GOROOT's time.Now() is shifted")
    q.add_argument("--goroot", required=True, help="the patched copy (patch's goroot=)")
    q.add_argument("--tolerance", type=int, default=DEFAULT_TOLERANCE_S,
                   help=f"seconds of slack (default {DEFAULT_TOLERANCE_S})")
    q.set_defaults(func=cmd_probe)
    v = sub.add_parser("verify-env",
                       help="check that `go` on PATH is the patched copy and GOTOOLCHAIN is local")
    v.add_argument("--goroot", required=True, help="the patched copy (patch's goroot=)")
    v.set_defaults(func=cmd_verify_env)
    c = sub.add_parser("cleanup", help="delete the temporary directory patch made for a copy")
    c.add_argument("--goroot", required=True, help="the patched copy (patch's goroot=)")
    c.set_defaults(func=cmd_cleanup)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    _lib_exitcodes.run(main)
