#!/usr/bin/env python3
"""go_clock_shift.py — a copy of a Go toolchain whose time.Now() runs ahead.

#4458. A test that compares against a fixed moment while the code under test
reads the real clock passes today and fails once the calendar walks past a
date written in a fixture (an `expires:` in the config, say). Nothing in a
normal test run moves the clock, so such a time bomb is invisible until the
day it goes off. This tool builds the toolchain the weekly clock-shift run
(.github/workflows/weekly-clock-shift.yaml) tests with: the same Go, except
that `time.Now()` returns a moment in the future.

    patch   copy GOROOT to OUT, then edit OUT/src/time/time.go: inside
            `func Now() Time`, right after the line
                sec, nsec, mono := runtimeNow()
            insert `sec += timeShiftSeconds`, and append
            `const timeShiftSeconds = <N>` to the file. Only the wall-clock
            seconds move; the monotonic reading does not, so durations and
            timers behave as before.
    probe   build and run a three-line program with OUT's `go` and check that
            the `time.Now()` it prints is the real time plus the shift written
            in OUT's time.go (within --tolerance seconds). This is what proves
            the edit took effect: an edit in the wrong place, a build that
            picked another GOROOT, or a Go release that reads the clock some
            other way would all leave the clock where it was.

TARGET (patch) is `+<N>d` (N days ahead) or `YYYY-MM-DD` (that day, 00:00 UTC,
reached at the moment `patch` runs). It must lie in the future.

Use the copy with GOTOOLCHAIN=local and OUT/bin first on PATH (or GOROOT=OUT):
without GOTOOLCHAIN=local a module's go.mod may make `go` switch to a
downloaded toolchain that carries no shift.

⛔ Fail-closed on the shape of time.go: `patch` refuses (exit 1) unless the
file has exactly one `func Now() Time {`, its body holds the anchor line
exactly once, and nothing was inserted before. A Go release that rewrites
Now() must stop the weekly run, never let it test with an unshifted clock.

Known limits (the workflow header repeats them): file modification times come
from the kernel and stay real, so a check that compares an mtime with
time.Now() sees a file written decades ago; and a shift past about 2083
breaks net/http/httptest's built-in certificate (it expires in 2084), past
2157 the monotonic encoding in Now() overflows.

Exit codes (scripts/tools/_lib_exitcodes.py): 0 done / the clock is shifted;
1 time.go does not have the expected shape (patch), or the clock is not
where the shift says (probe); 2 the invocation or the environment is wrong
(an OUT that exists, a GOROOT without src/time/time.go, a TARGET in the past).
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
    if shift <= 0:
        raise _lib_exitcodes.CallerError(
            f"TARGET {target!r} is not in the future (shift {shift} s)")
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
    out = Path(args.out)
    if not (src / TIME_GO).is_file():
        raise _lib_exitcodes.CallerError(f"{src} has no {TIME_GO.as_posix()}: not a GOROOT")
    _go_binary(src)
    if os.path.lexists(out):
        raise _lib_exitcodes.CallerError(f"{out} already exists; refusing to write into it")
    shift = shift_seconds(args.target, time.time())
    try:
        patched = patch_source((src / TIME_GO).read_text(encoding="utf-8"), shift)
    except ShapeError as exc:
        print(f"ERROR: {src / TIME_GO}: {exc}", file=sys.stderr)
        return EXIT_VIOLATION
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


def cmd_probe(args: argparse.Namespace) -> int:
    goroot = Path(args.goroot)
    go = _go_binary(goroot)
    try:
        shift = read_shift(goroot)
    except ShapeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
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
          f"(real {int(real)} + shift {shift}); tolerance {args.tolerance} s")
    if abs(seen - want) > args.tolerance:
        print(f"ERROR: time.Now() is {seen - int(real)} s from the real clock, not {shift} s: "
              "the shift is not in effect", file=sys.stderr)
        return EXIT_VIOLATION
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="go_clock_shift.py",
        description="Copy a Go toolchain and move its time.Now() into the future (#4458).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Exit codes: 0 done; 1 time.go has an unexpected shape / the clock "
               "is not shifted; 2 bad invocation or environment.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("patch", help="copy GOROOT to OUT and shift OUT's time.Now()")
    p.add_argument("--goroot", required=True, help="the toolchain to copy (`go env GOROOT`)")
    p.add_argument("--out", required=True, help="where the copy goes; must not exist")
    p.add_argument("--target", required=True,
                   help="`+<N>d` or `YYYY-MM-DD` (00:00 UTC): what time.Now() reads right after the patch")
    p.set_defaults(func=cmd_patch)
    q = sub.add_parser("probe", help="check that a patched GOROOT's time.Now() is shifted")
    q.add_argument("--goroot", required=True, help="the patched copy (patch's OUT)")
    q.add_argument("--tolerance", type=int, default=DEFAULT_TOLERANCE_S,
                   help=f"seconds of slack (default {DEFAULT_TOLERANCE_S})")
    q.set_defaults(func=cmd_probe)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    _lib_exitcodes.run(main)
