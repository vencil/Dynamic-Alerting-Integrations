"""No workflow cache key spells a Go version (#5021 B8).

Eight workflows keyed their Go module/build cache `<os>-go-1.26-<go.sum hash>`
while setup-go read the version from go.mod (test_go_toolchain_parity.py). The
literal is a second copy of the Go version that nothing bumps: after a go.mod
move to 1.27 the key still says 1.26, so a 1.27 build restores and re-saves
under a 1.26 name. The key now reads setup-go's `go-version` output instead.

Parsed, not grepped: every `actions/cache` step's `key` and `restore-keys`
across `.github/workflows/`. A Go version shape (`go-1.26`, `go1.26.4`,
`golang-1.26`) in either is red; so is a key that reads
`steps.<id>.outputs.go-version` when no earlier step in the job has that id
(the expression would be empty and every Go version would share one key).

Also: no setup-go step keeps its default cache without a
`cache-dependency-path` (there is no root go.sum; #5052 B4).
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml
from _tree import REPO_ROOT, repo_files

_GO_LITERAL = re.compile(r"\bgo(?:lang)?-?v?1\.\d+(?:\.\d+)?\b")
_GO_OUTPUT = re.compile(r"steps\.([A-Za-z0-9_-]+)\.outputs\.go-version")


def _workflows() -> list[Path]:
    out = [p for p in repo_files(".yml", ".yaml")
           if p.parent.relative_to(REPO_ROOT).as_posix() == ".github/workflows"]
    assert out, "no workflow found under .github/workflows"
    return out


def _cache_steps():
    for path in _workflows():
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job_id, job in ((doc or {}).get("jobs") or {}).items():
            ids: set[str] = set()
            for step in (job or {}).get("steps") or []:
                if str(step.get("uses", "")).startswith("actions/cache"):
                    w = step.get("with") or {}
                    yield (f"{path.name}::{job_id}", str(w.get("key", "")),
                           str(w.get("restore-keys", "")), set(ids))
                if step.get("id"):
                    ids.add(str(step["id"]))


def test_no_cache_key_spells_a_go_version() -> None:
    steps = list(_cache_steps())
    assert steps, "no actions/cache step parsed — the walker lost its sites"
    literal, dangling, derived = [], [], 0
    for where, key, restore, ids in steps:
        text = f"{key}\n{restore}"
        literal += [f"{where}: {m}" for m in _GO_LITERAL.findall(text)]
        for step_id in set(_GO_OUTPUT.findall(text)):
            derived += 1
            if step_id not in ids:
                dangling.append(f"{where}: steps.{step_id} is not an earlier step of the job")
    assert derived, "no cache key derives the Go version — the walker reads nothing"
    assert not literal, (
        "cache keys with a literal Go version (read setup-go's "
        "`steps.<id>.outputs.go-version` instead):\n  " + "\n  ".join(literal))
    assert not dangling, "\n  ".join(["cache keys reading a missing step:", *dangling])


def test_the_literal_pattern_catches_the_shapes_it_names() -> None:
    for bad in ("Linux-go-1.26-abc", "go1.26.4", "golang-1.27-", "go-v1.26"):
        assert _GO_LITERAL.search(bad), bad
    for ok in ("Linux-go-${{ steps.setup-go.outputs.go-version }}-",
               "vibe-dl-golangci-v2.12.2", "Linux-go-", "cargo-1.2"):
        assert not _GO_LITERAL.search(ok), ok


def dead_setup_go_caches(steps: list[dict]) -> list[str]:
    """setup-go steps left on the default `cache: true` with no
    `cache-dependency-path`: it looks for a go.sum at the repo root, which
    does not exist (the Go modules live under components/), so the restore
    always fails with a warning and nothing is saved (#5052 B4)."""
    out = []
    for index, step in enumerate(steps):
        if not str(step.get("uses", "")).startswith("actions/setup-go"):
            continue
        w = step.get("with") or {}
        off = str(w.get("cache", True)).lower() == "false"  # bool or "false"
        if not off and "cache-dependency-path" not in w:
            out.append(str(step.get("name") or f"#{index}"))
    return out


def test_setup_go_cache_is_off_or_names_its_go_sum() -> None:
    sites, bad = 0, []
    for path in _workflows():
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job_id, job in ((doc or {}).get("jobs") or {}).items():
            steps = (job or {}).get("steps") or []
            sites += sum(str(s.get("uses", "")).startswith("actions/setup-go")
                         for s in steps)
            bad += [f"{path.name}::{job_id}: {n}" for n in dead_setup_go_caches(steps)]
    assert sites, "no setup-go step parsed — the walker lost its sites"
    assert not bad, ("setup-go with the default cache and no "
                     "cache-dependency-path (set `cache: false`):\n  "
                     + "\n  ".join(bad))


def test_the_dead_cache_predicate_catches_the_shapes_it_names() -> None:
    go = "actions/setup-go@x"
    assert dead_setup_go_caches([{"uses": go, "with": {"go-version-file": "a/go.mod"}}])
    assert dead_setup_go_caches([{"uses": go, "with": {"cache": True}}])
    assert not dead_setup_go_caches([{"uses": go, "with": {"cache": False}}])
    assert not dead_setup_go_caches([{"uses": go, "with": {"cache": "false"}}])
    assert not dead_setup_go_caches(
        [{"uses": go, "with": {"cache-dependency-path": "a/go.sum"}}])
