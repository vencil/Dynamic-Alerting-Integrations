"""Unreachable functions in the threshold-exporter module only go down.

`deadcode ./...` (golang.org/x/tools/cmd/deadcode, pinned below) lists the
functions of components/threshold-exporter/app that no main of the module
reaches. Every one of them is listed in ALLOWLIST, under a group that says
why it is still there. The test is red when:

- deadcode reports a function the list does not name: delete the function,
  or add `<package dir> <func>` under the group that says why it stays;
- the list names a function deadcode no longer reports: delete that line
  (the list only shrinks);
- the `[tenant-api]` group is wrong: its entries must be reachable from a
  tenant-api main (that module imports this one's pkg/), and an entry of
  another group must not be;
- the `[testutil]` group is not exactly the reported internal/testutil
  functions.

The other groups' reasons are not checked. An entry is identified by package
and function name, never by line.

No `go` → skip; VIBE_REQUIRE_GO=1 (CI's python-tests-run) fails instead.
`go run <tool>@<version>` fetches the tool through the module proxy on a cold
module cache.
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
EXPORTER = REPO_ROOT / "components" / "threshold-exporter" / "app"
TENANT_API = REPO_ROOT / "components" / "tenant-api"
ALLOWLIST = Path(__file__).resolve().parent / "exporter_deadcode_allowlist.txt"
MODULE = "github.com/vencil/threshold-exporter"

#: The deadcode build the list was taken with; another version may report a
#: different set.
DEADCODE = "golang.org/x/tools/cmd/deadcode@v0.51.0"

TENANT_API_GROUP = "tenant-api"
TESTUTIL_GROUP = "testutil"
GROUPS = (TENANT_API_GROUP, TESTUTIL_GROUP, "test-only", "unused")
TESTUTIL_PKG = "internal/testutil"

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


def _rel(pkg_path: str) -> str:
    if pkg_path == MODULE:
        return "."
    assert pkg_path.startswith(MODULE + "/"), pkg_path
    return pkg_path[len(MODULE) + 1:]


def _go(args: list[str], cwd: Path) -> str:
    proc = subprocess.run(["go", *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", timeout=_TIMEOUT)
    if proc.returncode != 0:
        pytest.fail(f"`go {' '.join(args)}` in {cwd} exited {proc.returncode}:\n{proc.stderr}")
    return proc.stdout


def _deadcode(cwd: Path, *extra: str) -> set[tuple[str, str]]:
    doc = json.loads(_go(["run", DEADCODE, "-json", *extra, "./..."], cwd) or "[]")
    return {(_rel(p["Path"]), f["Name"]) for p in doc for f in p["Funcs"]}


def test_allowlist_parses():
    parse_allowlist(ALLOWLIST.read_text(encoding="utf-8"))


@pytest.mark.parametrize("text, why", [
    ("pkg/config Foo\n", "entry before any"),
    ("[nope] reason\npkg/config Foo\n", "unknown group"),
    ("[unused] reason\npkg/config Foo\npkg/config Foo\n", "duplicate"),
    ("[unused] reason\npkg/config Foo bar\n", "expected"),
])
def test_allowlist_parser_refuses(text, why):
    with pytest.raises(ValueError, match=why):
        parse_allowlist(text)


def test_deadcode_matches_the_allowlist():
    if shutil.which("go") is None:
        assert not _REQUIRE_GO, "VIBE_REQUIRE_GO=1 but `go` is not on PATH"
        pytest.skip("go not on PATH (set VIBE_REQUIRE_GO=1 to fail instead)")
    allowed = parse_allowlist(ALLOWLIST.read_text(encoding="utf-8"))
    found = _deadcode(EXPORTER)

    # What tenant-api's mains reach of this module: the packages it imports,
    # minus what deadcode reports unreachable from there.
    ta_pkgs = {_rel(p) for p in _go(["list", "-deps", "./..."], TENANT_API).split()
               if p == MODULE or p.startswith(MODULE + "/")}
    ta_dead = _deadcode(TENANT_API, "-filter", "^" + re.escape(MODULE) + "(/|$)")

    def reached_by_tenant_api(key: tuple[str, str]) -> bool:
        return key[0] in ta_pkgs and key not in ta_dead

    rel_allow = ALLOWLIST.relative_to(REPO_ROOT)
    problems: list[str] = []
    new = sorted(found - allowed.keys())
    if new:
        problems.append(
            "deadcode reports functions no main of the exporter module reaches, not in "
            f"{rel_allow}:\n" + "".join(f"  {p} {f}\n" for p, f in new)
            + "Delete each, or — if it must stay — add its line under the group that says why "
            "(a new reason is a new `[group] reason` line).")
    gone = sorted(allowed.keys() - found)
    if gone:
        problems.append(
            f"{rel_allow} names functions deadcode no longer reports (now reachable, or deleted):\n"
            + "".join(f"  {p} {f}\n" for p, f in gone) + "Delete these lines: the list only shrinks.")
    for key in sorted(found & allowed.keys()):
        group = allowed[key]
        if (group == TENANT_API_GROUP) != reached_by_tenant_api(key):
            problems.append(
                f"{key[0]} {key[1]} is under [{group}], but it is "
                + ("" if reached_by_tenant_api(key) else "not ")
                + "reachable from a tenant-api main: move it "
                + ("into" if reached_by_tenant_api(key) else "out of") + f" [{TENANT_API_GROUP}].")
        if (group == TESTUTIL_GROUP) != (key[0] == TESTUTIL_PKG):
            problems.append(
                f"{key[0]} {key[1]}: [{TESTUTIL_GROUP}] holds exactly the {TESTUTIL_PKG} functions.")
    assert not problems, "\n\n".join(problems)
