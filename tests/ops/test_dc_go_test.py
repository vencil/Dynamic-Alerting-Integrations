"""`make dc-go-test`'s module list is derived from the tracked go.mod files (#5021 PR-4).

scripts/ops/dc_go_test.sh used to carry a hand-written module table "kept in
sync with ci.yml"; a module added to the repo was simply not in it. Now the
list is `git ls-files '*go.mod'` minus an EXCLUDED table, and two more tables
(PKG_OVERRIDES, ALIASES) only decorate it. What can still rot is those three
tables: an entry naming a module that is gone does nothing and says nothing.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ops" / "dc_go_test.sh"

_BASH = shutil.which("bash")
needs_bash = pytest.mark.skipif(_BASH is None, reason="needs bash")


def _tracked_modules() -> set[str]:
    # The same safe.directory as dc_go_test.sh: `make dc-test` runs this as root
    # through docker exec, over a checkout another uid may own (#5021 PR-4 review).
    out = subprocess.run(["git", "-c", f"safe.directory={REPO}", "ls-files", "*go.mod"],
                         cwd=REPO, capture_output=True,
                         text=True, encoding="utf-8", check=True, timeout=60).stdout
    lines = [ln for ln in out.splitlines() if ln == "go.mod" or ln.endswith("/go.mod")]
    return {"." if ln == "go.mod" else ln[: -len("/go.mod")] for ln in lines}


def _table(name: str) -> list[tuple[str, str]]:
    """The `NAME=( "a|b" ... )` array of the script, as (left, right) pairs."""
    text = SCRIPT.read_text(encoding="utf-8")
    m = re.search(rf"^{name}=\(\n(.*?)^\)", text, re.MULTILINE | re.DOTALL)
    assert m, f"no {name}=( … ) array in {SCRIPT.name}"
    rows = re.findall(r'^\s*"([^"|]+)\|([^"]*)"', m.group(1), re.MULTILINE)
    assert rows, f"{name} parsed empty"
    return rows


@needs_bash
def test_the_list_is_every_tracked_module_but_the_excluded() -> None:
    proc = subprocess.run([_BASH, str(SCRIPT), "--list"], capture_output=True, text=True, encoding="utf-8",
                          check=False, timeout=60)
    assert proc.returncode == 0, proc.stderr
    listed = {ln.split("|")[1] for ln in proc.stdout.splitlines()}
    excluded = {d for d, _why in _table("EXCLUDED")}
    assert listed == _tracked_modules() - excluded, proc.stdout
    pkgs = {ln.split("|")[1]: ln.split("|")[2] for ln in proc.stdout.splitlines()}
    assert pkgs["components/tenant-api"] == "./cmd/... ./internal/...", pkgs


@pytest.mark.parametrize("table,col", [("EXCLUDED", 0), ("PKG_OVERRIDES", 0), ("ALIASES", 1)])
def test_every_table_row_names_a_tracked_module(table: str, col: int) -> None:
    modules = _tracked_modules()
    assert modules, "git ls-files found no go.mod"
    stale = [row for row in _table(table) if row[col] not in modules]
    assert not stale, f"{table} rows name no tracked go.mod (remove them): {stale}"


def test_every_exclusion_says_why() -> None:
    bare = [d for d, why in _table("EXCLUDED") if not why.strip()]
    assert not bare, f"EXCLUDED rows without a reason: {bare}"


def test_aliases_are_unique() -> None:
    names = [a for a, _d in _table("ALIASES")]
    assert len(names) == len(set(names)), names
