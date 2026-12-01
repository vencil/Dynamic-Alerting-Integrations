"""check_codename_leak reads the portal's sources through a parser (#4369).

Pinned contracts
----------------
1. **Only user-visible text is scanned** in ``tools/portal/src``: string
   literals, template literal text, JSX text and JSX attribute strings. ``//``,
   ``/* */`` and JSDoc comments and the YAML front matter (stripped by the
   build's own ``stripFrontmatter``) are not. A ``//`` inside a string is
   still a string.
2. **Diff mode**: a literal counts when any of its lines was added.
3. **No verdict is exit 2**: no node, or no typescript under the portal.
4. **Parity**: the pre-commit hook's ``files:`` matches exactly the tracked
   files under DEFAULT_SCAN_PATHS.

The parse is the real one (the lockfile's typescript under
tools/portal/node_modules), so those tests need ``make portal-deps``; without
it they skip, and with ``VIBE_REQUIRE_PORTAL_ESBUILD=1`` (the CI test jobs
install the portal deps) a missing install fails instead.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools" / "lint"))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools"))

import check_codename_leak as ccl  # noqa: E402

_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_codename_leak.py"
_PORTAL = REPO_ROOT / "tools" / "portal"


def _require_parser() -> None:
    if (_PORTAL / "node_modules" / "typescript" / "package.json").is_file() \
            and shutil.which("node"):
        return
    msg = "the portal's typescript is not installed (make portal-deps) or node is missing"
    if os.environ.get("VIBE_REQUIRE_PORTAL_ESBUILD") == "1":
        pytest.fail(f"VIBE_REQUIRE_PORTAL_ESBUILD=1 but {msg} — the CI install step regressed")
    pytest.skip(msg)


def _hits(tmp_path: Path, name: str, source: str, added: set[int] | None = None):
    """(line, match) of every finding in *source*, parsed as the lint does."""
    _require_parser()
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    nodes = ccl.extract_visible_text([path])[path]
    return [(ln, match) for ln, _label, match, _ in ccl.scan_nodes(nodes, added)]


# ── what is visible ────────────────────────────────────────────────────────

@pytest.mark.parametrize("source,line", [
    ("export const a = 'see PR-12';\n", 1),
    ('export const a = "http://x PR-12";\n', 1),          # `//` inside a string
    ("export const a = `see PR-12`;\n", 1),                # no substitution
    ("export const a = (n) => `${n} in PR-12 and ${n}`;\n", 1),   # template middle
    ("const n = 1;\nexport const a = `x\n${n}\nPR-12 tail`;\n", 4),  # template tail
    ("export default () => <p>\n  shipped in PR-12\n</p>;\n", 2),  # JSX text
    ('export default () => <p title="PR-12">x</p>;\n', 1),        # JSX attribute
    ("export default () => <p title={'PR-12'}>x</p>;\n", 1),
])
def test_user_visible_codenames_are_caught(tmp_path, source, line):
    assert _hits(tmp_path, "a.jsx", source) == [(line, "PR-12")]


@pytest.mark.parametrize("source", [
    "// PR-12 note\nexport const a = 1;\n",
    "export const a = 1; // PR-12 trailing\n",
    "/* PR-12 block */\nexport const a = 1;\n",
    "/**\n * JSDoc: shipped in PR-12\n */\nexport function f() { return 1; }\n",
    "export default () => <p>{/* PR-12 */}ok</p>;\n",
    "---\ntitle: tool\npurpose: |\n  from PR-12\n---\nexport const a = 'ok';\n",
])
def test_comments_and_front_matter_are_not_scanned(tmp_path, source):
    assert _hits(tmp_path, "a.jsx", source) == []


def test_front_matter_keeps_the_file_line_numbers(tmp_path):
    source = "---\ntitle: t\n---\nexport const a = 1;\nexport const b = 'PR-7';\n"
    assert _hits(tmp_path, "a.jsx", source) == [(5, "PR-7")]


@pytest.mark.parametrize("name", ["a.js", "a.ts", "a.tsx"])
def test_every_portal_suffix_is_parsed(tmp_path, name):
    source = "export const a: string = 'PR-3';\n" if name.startswith("a.t") \
        else "export const a = 'PR-3';\n"
    assert _hits(tmp_path, name, source) == [(1, "PR-3")]


def test_a_file_the_parser_cannot_read_is_no_verdict(tmp_path):
    _require_parser()
    path = tmp_path / "broken.jsx"
    path.write_text("export const a = 'PR-1';\nexport default () => <p>;\n", encoding="utf-8")
    with pytest.raises(ccl.PortalParseUnavailable, match="could not parse"):
        ccl.extract_visible_text([path])


# ── diff mode: the literal must touch an added line ────────────────────────

_MULTI = "export const a = `first\nPR-12 second\nthird`;\nexport const b = 'C-8';\n"


@pytest.mark.parametrize("added,want", [
    ({1}, [(2, "PR-12")]),        # an added line of the literal, not the hit's
    ({3}, [(2, "PR-12")]),
    ({4}, [(4, "C-8")]),
    ({5}, []),                    # an added line outside every literal
    (set(), []),
    (None, [(2, "PR-12"), (4, "C-8")]),   # full scan
])
def test_diff_mode_counts_a_literal_that_touches_an_added_line(tmp_path, added, want):
    assert _hits(tmp_path, "a.jsx", _MULTI, added) == want


_TEMPLATE = "export const a = (n) => `updated\n${n}\nPR-12 tail`;\nexport const b = 1;\n"


@pytest.mark.parametrize("added,want", [
    ({1}, [(3, "PR-12")]),        # only the head's line added: the tail is scanned too
    ({2}, [(3, "PR-12")]),        # the substitution's line: still the same template
    ({3}, [(3, "PR-12")]),
    ({4}, []),                    # outside the template
])
def test_diff_mode_counts_a_template_by_its_whole_expression(tmp_path, added, want):
    assert _hits(tmp_path, "a.jsx", _TEMPLATE, added) == want


def test_scan_nodes_gate_decides_not_the_piece():
    nodes = [(1, 1, "`updated ${", 1, 3), (3, 3, "} PR-12 tail`", 1, 3)]
    assert [h[0] for h in ccl.scan_nodes(nodes, {1})] == [3]
    assert ccl.scan_nodes(nodes, {4}) == []


def test_scan_nodes_intersection_without_a_parser():
    nodes = [(3, 5, "x\nPR-1 y\nz"), (9, 9, "'B-2'")]
    assert [h[:1] + h[2:3] for h in ccl.scan_nodes(nodes, {5})] == [(4, "PR-1")]
    assert ccl.scan_nodes(nodes, {6, 7, 8}) == []
    assert [h[0] for h in ccl.scan_nodes(nodes, {9, 3})] == [4, 9]


def test_only_portal_sources_are_parsed():
    src = REPO_ROOT / ccl.PORTAL_SRC
    assert ccl.is_portal_source(src / "x" / "a.jsx")
    assert ccl.is_portal_source(src / "a.ts")
    assert not ccl.is_portal_source(src / "x" / "README.md")
    assert not ccl.is_portal_source(_PORTAL / "build.mjs")
    assert not ccl.is_portal_source(REPO_ROOT / "docs" / "a.js")


# ── no verdict ─────────────────────────────────────────────────────────────

_ENV = {k: v for k, v in os.environ.items()
        if k not in ("PYTHONUNBUFFERED", "DA_TEST_CRASH_EXIT_CODE")}


@pytest.mark.parametrize("ci", [["--ci"], []], ids=["ci", "report"])
def test_no_node_is_exit_2(tmp_path, ci):
    proc = subprocess.run(
        [sys.executable, str(_SCRIPT), "--full-scan", *ci], capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=180,
        env=dict(_ENV, PATH=str(tmp_path / "empty-bin")), stdin=subprocess.DEVNULL)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "node is not available" in proc.stderr, proc.stderr
    assert ccl.PORTAL_SRC in proc.stderr


def test_no_typescript_under_the_portal_is_no_verdict(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node is not on PATH")
    portal = tmp_path / "portal"
    portal.mkdir()
    (portal / "package.json").write_text('{"name": "p", "type": "module"}', encoding="utf-8")
    (portal / "package-lock.json").write_text('{"packages": {}}', encoding="utf-8")
    src = tmp_path / "a.jsx"
    src.write_text("export const a = 'PR-1';\n", encoding="utf-8")
    with pytest.raises(ccl.PortalParseUnavailable) as exc:
        ccl.extract_visible_text([src], portal_dir=portal)
    # Not installed, or found in a parent directory's node_modules (which
    # node also searches): either way not the portal's own, so no verdict.
    why = str(exc.value)
    assert "typescript is not installed" in why or "typescript resolved outside" in why, why
    assert "make portal-deps" in why


def test_the_portal_tree_is_in_the_default_scan():
    assert ccl.PORTAL_SRC in ccl.DEFAULT_SCAN_PATHS


# ── parity: the hook's files: is DEFAULT_SCAN_PATHS ────────────────────────

def _hook_files_regex() -> re.Pattern[str]:
    cfg = yaml.safe_load((REPO_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hooks = [h for repo in cfg["repos"] for h in repo.get("hooks", [])
             if h.get("id") == "codename-leak-check"]
    assert len(hooks) == 1, hooks
    assert "files" in hooks[0], "codename-leak-check lost its files: filter"
    return re.compile(hooks[0]["files"])


def _in_scope(rel: str) -> bool:
    if rel.startswith(ccl.PORTAL_SRC + "/"):     # only the bundled sources
        return Path(rel).suffix.lower() in ccl.PORTAL_SOURCE_SUFFIXES
    return any(rel == e or rel.startswith(e.rstrip("/") + "/") for e in ccl.DEFAULT_SCAN_PATHS)


def _tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True,
                         check=True, timeout=60).stdout.decode("utf-8")
    files = [f for f in out.split("\0") if f]
    assert files, "git ls-files listed nothing"
    return files


def test_the_hook_triggers_on_every_file_the_script_scans():
    """Every file iter_files scans fires the hook: a commit touching it runs
    the lint locally, not only in CI."""
    pat = _hook_files_regex()
    scanned = [p.relative_to(REPO_ROOT).as_posix() for p in ccl.iter_files(ccl.DEFAULT_SCAN_PATHS)]
    assert any(s.startswith(ccl.PORTAL_SRC + "/") for s in scanned)
    missed = [s for s in scanned if not pat.search(s)]
    assert not missed, f"codename-leak-check files: misses {missed[:10]}"


def test_the_hook_files_are_exactly_the_scan_paths():
    """Over every tracked file, files: matches it iff it is under a
    DEFAULT_SCAN_PATHS entry — no file outside the scan pays for the hook,
    and an entry whose files do not exist yet is matched too."""
    pat = _hook_files_regex()
    tracked = _tracked()
    extra = [f for f in tracked if pat.search(f) and not _in_scope(f)]
    missing = [f for f in tracked if _in_scope(f) and not pat.search(f)]
    assert not extra, f"files: matches files outside DEFAULT_SCAN_PATHS: {extra[:10]}"
    assert not missing, f"files: misses files under DEFAULT_SCAN_PATHS: {missing[:10]}"
    for entry in ccl.DEFAULT_SCAN_PATHS:
        probe = entry if (REPO_ROOT / entry).is_file() or "." in Path(entry).name \
            else f"{entry}/probe.jsx" if entry == ccl.PORTAL_SRC else f"{entry}/probe.md"
        assert pat.search(probe), f"files: does not match the entry {entry!r}"
    for outside in ("CHANGELOG.md", "docs/internal/dev-rules.md", "tools/portal/build.mjs",
                    "tools/portal/srcx/a.jsx", "docs/README.md",
                    f"{ccl.PORTAL_SRC}/x/README.md", f"{ccl.PORTAL_SRC}/x/data.json"):
        assert not pat.search(outside), outside
