"""Unreachable code in the tenant-api module only goes down.

Two lists, one file (tenant_api_deadcode_allowlist.txt), both only shrink:

1. (this test) `deadcode ./...` (golang.org/x/tools/cmd/deadcode, pinned below) lists the
   functions of components/tenant-api that no main reaches. Every one is named
   under the group that says why it stays. Red when deadcode reports one the
   list does not name, when the list names one deadcode no longer reports, or
   when `[test-package]` is not exactly the reported functions of the packages
   that exist to serve tests (internal/testutil and every package whose name
   ends in `test`).

2. deadcode cannot see unused methods of gitops.Writer: the type is converted
   to an interface, so every method counts as reachable. The exported Writer
   methods production code never uses must be exactly the `[writer-test-only]`
   group. That check resolves uses with go/types (a Write on an
   http.ResponseWriter is not a Write on Writer), so it is a Go test:
   components/tenant-api/internal/gitops/writer_surface_test.go. This file
   only parses the group.

The other groups' reasons are not checked. An entry is a package dir and a
function name, never a line.

No `go` → the deadcode test skips; VIBE_REQUIRE_GO=1 (CI's python-tests-run)
fails instead.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TENANT_API = REPO_ROOT / "components" / "tenant-api"
ALLOWLIST = Path(__file__).resolve().parent / "tenant_api_deadcode_allowlist.txt"
MODULE = "github.com/vencil/tenant-api"

#: The deadcode build the list was taken with; another version may report a
#: different set.
DEADCODE = "golang.org/x/tools/cmd/deadcode@v0.51.0"

TEST_PACKAGE_GROUP = "test-package"
WRITER_GROUP = "writer-test-only"
GROUPS = (TEST_PACKAGE_GROUP, "test-only", "slated", WRITER_GROUP)

_GROUP_RE = re.compile(r"^\[([a-z-]+)\]\s+\S")
_ENTRY_RE = re.compile(r"^(\S+) (\S+)$")

_REQUIRE_GO = os.environ.get("VIBE_REQUIRE_GO") == "1"
_TIMEOUT = 900


def parse_allowlist(text: str) -> dict[tuple[str, str], str]:
    """(package dir, func) → group. Raises ValueError on a malformed line,
    an unknown group, an entry before any group, or a duplicate entry."""
    out: dict[tuple[str, str], str] = {}
    group = None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _GROUP_RE.match(line)
        if m:
            group = m.group(1)
            if group not in GROUPS:
                raise ValueError(f"line {n}: unknown group [{group}] (known: {', '.join(GROUPS)})")
            continue
        m = _ENTRY_RE.match(line)
        if not m:
            raise ValueError(f"line {n}: expected `[group] reason` or `<package dir> <func>`, got {raw!r}")
        if group is None:
            raise ValueError(f"line {n}: entry before any `[group] reason` line")
        key = (m.group(1), m.group(2))
        if key in out:
            raise ValueError(f"line {n}: duplicate entry {key[0]} {key[1]}")
        out[key] = group
    return out


def is_test_package(pkg_dir: str) -> bool:
    return pkg_dir == "internal/testutil" or pkg_dir.rsplit("/", 1)[-1].endswith("test")


def _rel(pkg_path: str) -> str:
    if pkg_path == MODULE:
        return "."
    assert pkg_path.startswith(MODULE + "/"), pkg_path
    return pkg_path[len(MODULE) + 1:]


def _deadcode() -> set[tuple[str, str]]:
    proc = subprocess.run(["go", "run", DEADCODE, "-json", "./..."], cwd=TENANT_API,
                          capture_output=True, text=True, encoding="utf-8", timeout=_TIMEOUT)
    if proc.returncode != 0:
        pytest.fail(f"deadcode in {TENANT_API.as_posix()} exited {proc.returncode}:\n{proc.stderr}")
    doc = json.loads(proc.stdout or "[]")
    return {(_rel(p["Path"]), f["Name"]) for p in doc for f in p["Funcs"]}


def _allowed() -> dict[tuple[str, str], str]:
    return parse_allowlist(ALLOWLIST.read_text(encoding="utf-8"))


def test_allowlist_parses():
    _allowed()


@pytest.mark.parametrize("text, why", [
    ("internal/ws NewHub\n", "entry before any"),
    ("[nope] reason\ninternal/ws NewHub\n", "unknown group"),
    ("[slated] reason\ninternal/ws NewHub\ninternal/ws NewHub\n", "duplicate"),
    ("[slated] reason\ninternal/ws NewHub extra\n", "expected"),
])
def test_allowlist_parser_refuses(text, why):
    with pytest.raises(ValueError, match=why):
        parse_allowlist(text)


def test_deadcode_matches_the_allowlist():
    if shutil.which("go") is None:
        assert not _REQUIRE_GO, "VIBE_REQUIRE_GO=1 but `go` is not on PATH"
        pytest.skip("go not on PATH (set VIBE_REQUIRE_GO=1 to fail instead)")
    allowed = {k: g for k, g in _allowed().items() if g != WRITER_GROUP}
    found = _deadcode()
    rel = ALLOWLIST.relative_to(REPO_ROOT).as_posix()
    problems: list[str] = []
    new = sorted(found - allowed.keys())
    if new:
        problems.append(
            f"deadcode reports functions no tenant-api main reaches, not in {rel}:\n"
            + "".join(f"  {p} {f}\n" for p, f in new)
            + "Delete each, or — if it must stay — add its line under the group that says why "
            "(a new reason is a new `[group] reason` line).")
    gone = sorted(allowed.keys() - found)
    if gone:
        problems.append(
            f"{rel} names functions deadcode no longer reports (now reachable, or deleted):\n"
            + "".join(f"  {p} {f}\n" for p, f in gone) + "Delete these lines: the list only shrinks.")
    for key in sorted(found & allowed.keys()):
        if (allowed[key] == TEST_PACKAGE_GROUP) != is_test_package(key[0]):
            problems.append(
                f"{key[0]} {key[1]}: [{TEST_PACKAGE_GROUP}] holds exactly the functions of "
                "internal/testutil and the packages named *test.")
    assert not problems, "\n\n".join(problems)


def test_deadcode_pin_matches_the_exporter_ratchet():
    """docs/internal/toolchain-versions.md promises one deadcode version for
    both ratchets: an upgrade must reconcile both lists in the same PR."""
    text = (Path(__file__).resolve().parent / "test_exporter_deadcode_ratchet.py").read_text(encoding="utf-8")
    pins = re.findall(r'^DEADCODE = "([^"]+)"$', text, re.M)
    assert pins == [DEADCODE], (
        f"tests/ops/test_exporter_deadcode_ratchet.py pins deadcode {pins}, this test {DEADCODE}: "
        "move both to the same version and reconcile both allowlists.")
