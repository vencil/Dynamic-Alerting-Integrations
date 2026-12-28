"""Tests for scripts/tools/lint/validate_docs_versions.py.

Gap 4 (TRK-007 backlog) — fifth lint self-test, the **P0** entry. The
file is 1109 LOC of mixed concerns (~25 check_* functions); rather
than chase 100% coverage, this PR focuses on the load-bearing
public surface:

  - The Issue dataclass shape (used by every check_* return path)
  - The parser-style helpers (read_source_versions, count_rule_packs,
    count_bilingual_pairs) — these define what the checks compare
    against, so a bug here cascades into every check_*
  - The shared IO helpers (_cached_rglob,
    _collect_scannable_files, _read_cached) — caching layer that
    every check_* relies on
  - Two representative check_* functions (check_da_tools_version,
    check_exporter_version) — covers the common pattern: "expected"
    arg + scan files + Issue list
  - main CLI smoke (--ci exit semantics, --json shape, repo regression)

Future PRs can extend this with the other 20+ check_* functions if
the validate_docs_versions decomp ever happens. For now the goal is
just "the load-bearing primitives are pinned" so any future regex /
cache regression is caught.

Pattern matches the prior Gap 4 PRs (#334, #335, #336, #337):
importlib.util loader + tmp_path + monkeypatch on module-level
constants.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "validate_docs_versions.py"

# The script imports `from _version_patterns import ...` — add the lint
# dir to sys.path so the import resolves when we exec via importlib.
_LINT_DIR = str(REPO_ROOT / "scripts" / "tools" / "lint")

# #1511: the tool-file predicate is shared with both writers now; see
# tests/shared/test_lib_toolcount.py for the synthetic-tree assertions.
_TOOLS_DIR = str(REPO_ROOT / "scripts" / "tools")

import _lib_toolcount as _toolcount  # noqa: E402
from _lib_exitcodes import emit_result  # noqa: E402  (#3216: in-process main() → exit status)
from _pysource import parse_py  # noqa: E402
from _workflow_steps import load_precommit  # noqa: E402

_spec = importlib.util.spec_from_file_location("validate_docs_versions", _SCRIPT)
mod = importlib.util.module_from_spec(_spec)
sys.modules["validate_docs_versions"] = mod
_spec.loader.exec_module(mod)


@pytest.fixture(autouse=True)
def _clear_caches():
    """Clear module-level caches between tests so each test sees a clean state."""
    mod._FILE_CACHE.clear()
    mod._CONTENT_CACHE.clear()
    mod._RGLOB_CACHE.clear()
    yield
    mod._FILE_CACHE.clear()
    mod._CONTENT_CACHE.clear()
    mod._RGLOB_CACHE.clear()


def _checks_called_by_main() -> set:
    """Every `check_*` that `main()` calls, read from its AST.

    Derived rather than listed: a hand-copied list is the thing that goes
    stale when a check is added or retired (#1611).
    """
    import ast
    tree = parse_py(_SCRIPT)
    main = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == "main")
    return {n.func.id for n in ast.walk(main)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            and n.func.id.startswith("check_")}


def _unlisted_tool_subdirs(tools_dir: Path, listed) -> list:
    """Subdirectories that hold tools but are not in the counted scope.

    A directory carrying an `__init__.py` is a package — library code the
    tool scan has never included — so it is not reported.
    """
    out = []
    for sub in sorted(p for p in tools_dir.iterdir() if p.is_dir()):
        if sub.name in listed or sub.name == "__pycache__":
            continue
        if (sub / "__init__.py").exists():
            continue
        if any(not f.name.startswith(_toolcount.HELPER_PREFIX)
               for f in sub.glob("*.py")):
            out.append(sub.name)
    return out


def _write(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")


# ============================================================
# Issue dataclass
# ============================================================


class TestIssue:

    def test_basic_fields(self):
        i = mod.Issue("my-check", "error", "x.md", 42, "boom")
        assert i.check == "my-check"
        assert i.severity == "error"
        assert i.file == "x.md"
        assert i.line == 42
        assert i.message == "boom"

    def test_to_dict_round_trip(self):
        i = mod.Issue("c", "warn", "f", 1, "m")
        d = i.to_dict()
        assert d == {
            "check": "c",
            "severity": "warn",
            "file": "f",
            "line": 1,
            "message": "m",
        }

    def test_to_dict_is_json_serializable(self):
        # Property: every Issue can be json.dumps'd without conversion.
        i = mod.Issue("c", "error", "f.md", 10, "中文 message")
        s = json.dumps(i.to_dict(), ensure_ascii=False)
        assert "中文 message" in s


# ============================================================
# _cached_rglob — cache behavior
# ============================================================


class TestCachedRglob:

    def test_returns_matching_files(self, tmp_path):
        _write(tmp_path / "a.md", "")
        _write(tmp_path / "b.md", "")
        _write(tmp_path / "c.txt", "")
        result = mod._cached_rglob(tmp_path, "*.md")
        names = sorted(p.name for p in result)
        assert names == ["a.md", "b.md"]

    def test_caches_repeated_calls(self, tmp_path):
        # Property: second call doesn't re-walk the FS — it returns the
        # exact same list object from the cache.
        _write(tmp_path / "a.md", "")
        first = mod._cached_rglob(tmp_path, "*.md")
        # Add another file AFTER the first call.
        _write(tmp_path / "b.md", "")
        second = mod._cached_rglob(tmp_path, "*.md")
        # Second call returns the cached result (b.md not seen).
        assert first == second
        assert len(second) == 1


# ============================================================
# _read_cached
# ============================================================


class TestReadCached:

    def test_returns_file_content(self, tmp_path):
        f = tmp_path / "x.md"
        _write(f, "hello world")
        assert mod._read_cached(f) == "hello world"

    def test_caches_repeated_reads(self, tmp_path):
        # Property: cache means a mutation between reads is invisible
        # within the same run.
        f = tmp_path / "x.md"
        _write(f, "first")
        first = mod._read_cached(f)
        _write(f, "SECOND")
        second = mod._read_cached(f)
        assert first == second == "first"  # cached value wins


# #4295: a scanned file that is not regular, unreadable or not UTF-8 is one
# line at rc 2 (`OutputWriteError(action="read")`, which main's decorator
# turns into that line), not a hang or the crash handler. A FIFO is read in a
# child process: if the refusal regressed, the read would block this one.
_CHILD = """
import importlib.util, sys
sys.path[:0] = [{lint!r}, {tools!r}]
spec = importlib.util.spec_from_file_location("vdv", {script!r})
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
from _lib_output import OutputWriteError
from pathlib import Path
root = Path({root!r})
{body}
"""


def _child(tmp_path, body):
    code = _CHILD.format(lint=_LINT_DIR, tools=_TOOLS_DIR, script=str(_SCRIPT),
                         root=str(tmp_path), body=body)
    return subprocess.run([sys.executable, "-c", code], capture_output=True,
                          encoding="utf-8", timeout=30)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this platform")
def test_a_scanned_fifo_is_refused_before_the_read(tmp_path):
    os.mkfifo(tmp_path / "x.md")
    proc = _child(tmp_path, (
        "try:\n"
        "    mod._read_cached(root / 'x.md')\n"
        "except OutputWriteError as e:\n"
        "    print(e)\n"))
    assert proc.returncode == 0, proc.stderr
    assert "x.md" in proc.stdout and "not a regular file" in proc.stdout


@pytest.mark.parametrize("source", ["DA_TOOLS_VERSION", "CHART_YAML"])
@pytest.mark.parametrize("case", ["fifo", "not_utf8", "dangling"])
def test_a_version_source_it_cannot_read_is_named(tmp_path, source, case):
    """The files the versions are read from go through the same read as the
    scanned docs: a FIFO is refused before the read, not a hang; non-UTF-8 is
    a named read error, not the crash handler."""
    src = tmp_path / "src.txt"
    if case == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("no FIFOs on this platform")
        os.mkfifo(src)
    elif case == "dangling":
        from _platform_fs import symlink_or_skip
        symlink_or_skip(tmp_path / "nowhere.txt", src)
    else:
        src.write_bytes(b"version: \xff\n")
    proc = _child(tmp_path, (
        f"mod.{source} = root / 'src.txt'\n"
        "try:\n"
        "    mod.read_source_versions()\n"
        "except OutputWriteError as e:\n"
        "    print(e)\n"))
    assert proc.returncode == 0, proc.stderr
    why = {"fifo": "not a regular file", "not_utf8": "not UTF-8",
           # errno, not strerror: Windows words a missing path differently.
           "dangling": "(errno 2)"}[case]
    assert "src.txt" in proc.stdout and why in proc.stdout, proc.stdout


def test_a_dangling_version_source_is_named_by_its_own_path(monkeypatch, tmp_path):
    from _platform_fs import symlink_or_skip
    link = tmp_path / "VERSION"
    symlink_or_skip(tmp_path / "nowhere", link)
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mod, "DA_TOOLS_VERSION", link)
    assert mod._ssot_source_label("tools") == "VERSION"


@pytest.mark.parametrize("case", ["not_utf8", "dangling"])
def test_an_unreadable_scanned_file_is_named(tmp_path, case):
    f = tmp_path / "x.md"
    if case == "not_utf8":
        f.write_bytes(b"bilingual-99%20pairs \xff\n")
    else:
        from _platform_fs import symlink_or_skip
        symlink_or_skip(tmp_path / "nowhere.md", f)
    import _lib_output
    with pytest.raises(_lib_output.OutputWriteError, match="x.md"):
        mod._read_cached(f)


@pytest.mark.parametrize("case", ["not_utf8", "dangling"])
def test_a_bilingual_pair_it_cannot_read_is_named_not_skipped(tmp_path, monkeypatch, case):
    docs = tmp_path / "docs"
    docs.mkdir()
    if case == "not_utf8":
        (docs / "g.md").write_bytes(b"\xff")
    else:  # the old code's `except OSError: continue` dropped this pair silently
        from _platform_fs import symlink_or_skip
        symlink_or_skip(docs / "nowhere.md", docs / "g.md")
    _write(docs / "g.en.md", "")
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(mod, "DOCS_DIR", docs)
    import _lib_output
    with pytest.raises(_lib_output.OutputWriteError, match="g.md"):
        mod.check_bilingual_number_consistency()


def test_main_ends_a_read_error_at_rc_2_one_line(tmp_path):
    """The real `main`, its scan narrowed to one non-UTF-8 file: rc 2 and
    one stderr line naming it, no traceback."""
    (tmp_path / "x.md").write_bytes(b"\xff")
    proc = _child(tmp_path, (
        "import _lib_exitcodes\n"
        "mod._collect_scannable_files = lambda *a, **k: [root / 'x.md']\n"
        "sys.argv = ['validate_docs_versions.py']\n"
        "_lib_exitcodes.run(mod.main)\n"))
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "Traceback" not in proc.stderr
    errors = [ln for ln in proc.stderr.splitlines() if ln.strip()]
    assert len(errors) == 1 and "x.md" in errors[0] and "not UTF-8" in errors[0], proc.stderr


# ============================================================
# _collect_scannable_files
# ============================================================


class TestCollectScannableFiles:

    def test_finds_md_in_docs(self, tmp_path, monkeypatch):
        docs = tmp_path / "docs"
        docs.mkdir()
        _write(docs / "guide.md", "")
        _write(docs / "guide.jsx", "")
        # Patch all pertinent module constants.
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "ROOT_FILES", ())
        # The cache key includes the extensions tuple — clear so monkeypatch
        # takes effect.
        mod._FILE_CACHE.clear()
        mod._RGLOB_CACHE.clear()

        result = mod._collect_scannable_files(extensions=(".md",), include_ci=False)
        names = sorted(p.name for p in result)
        assert "guide.md" in names

    def test_include_ci_false_excludes_workflows(self, tmp_path, monkeypatch):
        docs = tmp_path / "docs"
        docs.mkdir()
        gh = tmp_path / ".github"
        gh.mkdir()
        _write(gh / "workflow.yaml", "")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "ROOT_FILES", ())
        mod._FILE_CACHE.clear()
        mod._RGLOB_CACHE.clear()

        result = mod._collect_scannable_files(
            extensions=(".md",), include_ci=False)
        # workflow.yaml MUST NOT appear when include_ci=False.
        assert all(p.name != "workflow.yaml" for p in result)

    def test_root_files_added_when_present(self, tmp_path, monkeypatch):
        docs = tmp_path / "docs"
        docs.mkdir()
        _write(tmp_path / "README.md", "")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "ROOT_FILES", ("README.md", "missing.md"))
        mod._FILE_CACHE.clear()
        mod._RGLOB_CACHE.clear()

        result = mod._collect_scannable_files(
            extensions=(".md",), include_ci=False)
        names = [p.name for p in result]
        assert "README.md" in names
        # Missing files are silently skipped.
        assert "missing.md" not in names


# ============================================================
# read_source_versions
# ============================================================


class TestReadSourceVersions:

    def test_both_sources_present(self, tmp_path, monkeypatch):
        # Property: when both SOT files exist with valid content,
        # both keys appear in the result.
        # da-tools VERSION
        ver_file = tmp_path / "VERSION"
        _write(ver_file, "2.7.0")
        # Chart.yaml
        chart = tmp_path / "Chart.yaml"
        _write(chart, 'apiVersion: v2\nappVersion: "2.5.0"\n')
        monkeypatch.setattr(mod, "DA_TOOLS_VERSION", ver_file)
        monkeypatch.setattr(mod, "CHART_YAML", chart)

        result = mod.read_source_versions()
        assert result.get("tools") == "2.7.0"
        assert result.get("exporter") == "2.5.0"

    def test_missing_files_silently_skipped(self, tmp_path, monkeypatch):
        # Property: missing SOT files don't raise — they just don't
        # contribute their key to the dict.
        monkeypatch.setattr(mod, "DA_TOOLS_VERSION", tmp_path / "no")
        monkeypatch.setattr(mod, "CHART_YAML", tmp_path / "no2")

        result = mod.read_source_versions()
        assert result == {}

    def test_invalid_version_string_skipped(self, tmp_path, monkeypatch):
        # Property: a VERSION file whose content doesn't match the
        # numeric pattern is dropped.
        ver_file = tmp_path / "VERSION"
        _write(ver_file, "not-a-version")
        monkeypatch.setattr(mod, "DA_TOOLS_VERSION", ver_file)
        monkeypatch.setattr(mod, "CHART_YAML", tmp_path / "no")

        result = mod.read_source_versions()
        assert "tools" not in result


# ============================================================
# count_rule_packs
# ============================================================


class TestCountRulePacks:

    def test_recording_and_alert_separation(self, tmp_path, monkeypatch):
        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        _write(rule_packs / "rule-pack-db.yaml",
            "groups:\n"
            "  - name: db-rec\n"
            "    rules:\n"
            "      - record: db_metric:rate\n"
            "        expr: rate(x[5m])\n"
            "      - record: db_metric:max\n"
            "        expr: max_over_time(x[5m])\n"
            "  - name: db-alert\n"
            "    rules:\n"
            "      - alert: HighLatency\n"
            "        expr: x > 100\n"
        )
        monkeypatch.setattr(mod, "RULE_PACKS_DIR", rule_packs)

        counts = mod.count_rule_packs()
        assert counts["pack_count"] == 1
        assert counts["recording"] == 2
        assert counts["alert"] == 1
        assert counts["total"] == 3
        assert "db" in counts["per_pack"]

    def test_the_configmap_copies_are_not_counted(self, tmp_path, monkeypatch):
        # A ConfigMap is a copy of a pack, held equal to it (and an orphan
        # refused) by generate_rulepack_configmaps --check: the count reads
        # the packs only, so neither a copy with more rules nor a ghost one
        # changes it.
        rule_packs = tmp_path / "rule-packs"
        k8s = tmp_path / "k8s" / "03-monitoring"
        rule_packs.mkdir()
        k8s.mkdir(parents=True)
        _write(rule_packs / "rule-pack-db.yaml",
            "groups:\n  - name: db\n    rules:\n"
            "      - alert: A1\n        expr: x > 1\n"
        )
        for name in ("db", "ghost"):
            _write(k8s / f"configmap-rules-{name}.yaml",
                "kind: ConfigMap\n"
                f"metadata: {{ name: prometheus-rules-{name} }}\n"
                "data:\n"
                "  rules.yaml: |\n"
                "    groups:\n"
                f"      - name: {name}\n"
                "        rules:\n"
                "          - alert: G1\n"
                "            expr: x > 1\n"
                "          - alert: G2\n"
                "            expr: x > 2\n"
            )
        monkeypatch.setattr(mod, "RULE_PACKS_DIR", rule_packs)

        counts = mod.count_rule_packs()
        assert counts["pack_count"] == 1
        assert counts["per_pack"] == {"db": {"recording": 0, "alert": 1}}

    def test_a_compiled_pack_is_not_platform_coverage(self, tmp_path, monkeypatch):
        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        for name in ("db", "custom-alerts"):
            _write(rule_packs / f"rule-pack-{name}.yaml",
                "groups:\n  - name: g\n    rules:\n"
                "      - alert: A1\n        expr: x > 1\n"
            )
        monkeypatch.setattr(mod, "RULE_PACKS_DIR", rule_packs)

        assert set(mod.count_rule_packs()["per_pack"]) == {"db"}

    def test_empty_dirs_yield_zero(self, tmp_path, monkeypatch):
        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        monkeypatch.setattr(mod, "RULE_PACKS_DIR", rule_packs)

        counts = mod.count_rule_packs()
        assert counts["pack_count"] == 0
        assert counts["recording"] == 0
        assert counts["alert"] == 0
        assert counts["total"] == 0


# ============================================================
# count_bilingual_pairs
# ============================================================


class TestCountBilingualPairs:

    def test_zero_when_no_pairs(self, tmp_path, monkeypatch):
        docs = tmp_path / "docs"
        docs.mkdir()
        # No .en.md anywhere.
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        mod._RGLOB_CACHE.clear()
        assert mod.count_bilingual_pairs() == 0

    def test_counts_docs_and_rule_packs_and_root(self, tmp_path, monkeypatch):
        docs = tmp_path / "docs"
        rule_packs = tmp_path / "rule-packs"
        docs.mkdir()
        rule_packs.mkdir()
        # docs/
        _write(docs / "guide.en.md", "")
        _write(docs / "intro.en.md", "")
        # rule-packs/
        _write(rule_packs / "db.en.md", "")
        # root README
        _write(tmp_path / "README.en.md", "")
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        mod._RGLOB_CACHE.clear()
        assert mod.count_bilingual_pairs() == 4

    def test_the_root_readme_alias_is_not_counted_twice(
            self, tmp_path, monkeypatch):
        """⛔ `docs/README-root.en.md` is a symlink to the root `README.en.md`.

        The function adds the root README explicitly, so counting the docs/
        tree naively sees the same document twice. On the real repo that was
        96 against 95 distinct documents — and 96 is the number `--fix` writes
        into the README badge, so the inflated count ships.

        The alias is created here as a plain file on purpose: the guard is
        name-based, because a checkout without symlink support materialises
        these as 12-byte path stubs and `is_symlink()` would answer
        differently per platform.
        """
        docs = tmp_path / "docs"
        docs.mkdir()
        _write(docs / "guide.en.md", "")
        _write(docs / "README-root.en.md", "")   # the alias
        _write(tmp_path / "README.en.md", "")    # what it points at
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        mod._RGLOB_CACHE.clear()
        assert mod.count_bilingual_pairs() == 2, (
            "guide + root README = 2 distinct pairs; the alias must not add "
            "a third")

    def test_a_document_merely_named_like_a_doc_is_still_counted(
            self, tmp_path, monkeypatch):
        """Positive control for the skip above.

        Without this, narrowing the alias set until it swallowed the whole
        docs/ tree would leave the previous test green — "counts fewer" always
        satisfies an assertion that something is not double-counted.
        """
        docs = tmp_path / "docs"
        docs.mkdir()
        _write(docs / "README.en.md", "")          # NOT the alias name
        _write(docs / "CHANGELOG-notes.en.md", "")  # NOT the alias name
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        mod._RGLOB_CACHE.clear()
        assert mod.count_bilingual_pairs() == 2, (
            "the skip is keyed on the exact alias names, not a prefix")


# ============================================================
# check_da_tools_version (representative check_*)
# ============================================================


class TestCheckDaToolsVersion:

    def test_no_drift_yields_no_issues(self, tmp_path, monkeypatch):
        # Property: when every reference matches expected version, no issues.
        docs = tmp_path / "docs"
        docs.mkdir()
        _write(docs / "guide.md",
            "Use `da-tools:v2.7.0` to run.\n"
            "Or `da-tools:2.7.0` (no v prefix).\n"
        )
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "ROOT_FILES", ())
        mod._FILE_CACHE.clear()
        mod._RGLOB_CACHE.clear()
        mod._CONTENT_CACHE.clear()

        issues = mod.check_da_tools_version("2.7.0")
        assert issues == []

    def test_old_version_drift_flagged(self, tmp_path, monkeypatch):
        docs = tmp_path / "docs"
        docs.mkdir()
        _write(docs / "guide.md",
            "Use `da-tools:v2.5.0` (old version).\n"
        )
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "ROOT_FILES", ())
        mod._FILE_CACHE.clear()
        mod._RGLOB_CACHE.clear()
        mod._CONTENT_CACHE.clear()

        issues = mod.check_da_tools_version("2.7.0")
        assert len(issues) == 1
        assert issues[0].severity == "error"
        assert "2.5.0" in issues[0].message
        assert "2.7.0" in issues[0].message

    def test_changelog_skipped(self, tmp_path, monkeypatch):
        # Property: CHANGELOG.md is in skip_names — historical refs
        # to old versions there are NOT flagged (rewriting them would
        # rewrite history).
        docs = tmp_path / "docs"
        docs.mkdir()
        _write(docs / "CHANGELOG.md",
            "## v2.5.0\nUsed `da-tools:v2.5.0`.\n"
        )
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "ROOT_FILES", ())
        mod._FILE_CACHE.clear()
        mod._RGLOB_CACHE.clear()
        mod._CONTENT_CACHE.clear()

        issues = mod.check_da_tools_version("2.7.0")
        assert issues == []


# ============================================================
# check_exporter_version (representative check_*)
# ============================================================


class TestCheckExporterVersion:

    def test_no_drift_yields_no_issues(self, tmp_path, monkeypatch):
        docs = tmp_path / "docs"
        docs.mkdir()
        _write(docs / "guide.md",
            "Use `threshold-exporter:v2.5.0`.\n"
        )
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "ROOT_FILES", ())
        mod._FILE_CACHE.clear()
        mod._RGLOB_CACHE.clear()
        mod._CONTENT_CACHE.clear()

        issues = mod.check_exporter_version("2.5.0")
        assert issues == []

    def test_drift_flagged(self, tmp_path, monkeypatch):
        docs = tmp_path / "docs"
        docs.mkdir()
        _write(docs / "guide.md",
            "Use `threshold-exporter:v2.4.0` (old).\n"
        )
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "ROOT_FILES", ())
        mod._FILE_CACHE.clear()
        mod._RGLOB_CACHE.clear()
        mod._CONTENT_CACHE.clear()

        issues = mod.check_exporter_version("2.5.0")
        assert len(issues) == 1
        assert "2.4.0" in issues[0].message
        assert issues[0].severity == "error"


# ============================================================
# Repo-level smoke regression guard
# ============================================================


@pytest.fixture(scope="module")
def repo_json_baseline():
    """`main(["--json"])` against the real tree, run once per module.

    Three tests below only READ the real-tree answer (the JSON smoke test,
    the readable-source control, and the "before" half of the
    unreadable-source differential). Each full run walks the whole input
    set — CI's `--durations` showed ~9–15 s per run on the 4-core runner —
    so the read-only consumers share one. Tests that monkeypatch the tool
    keep their own runs: a baseline taken under a patch would not be one.

    Returned as (payload, exit_code_or_None). `sys.argv` and stdout are
    restored here rather than by `monkeypatch`/`capsys`, which are
    function-scoped and cannot serve a module fixture. The tool's caches
    are cleared first, the same way the autouse fixture does per test.
    """
    import contextlib
    import io
    mod._FILE_CACHE.clear()
    mod._CONTENT_CACHE.clear()
    mod._RGLOB_CACHE.clear()
    saved_argv = sys.argv
    sys.argv = ["validate_docs_versions", "--json"]
    out = io.StringIO()
    code = None
    try:
        with contextlib.redirect_stdout(out):
            try:
                code = emit_result(mod.main())  # #3216: run()'s step
            except SystemExit as exc:
                code = exc.code
    finally:
        sys.argv = saved_argv
    return json.loads(out.getvalue()), code


class TestRepoSmoke:

    def test_repo_actually_runs(self, monkeypatch):
        """The shipped repo must run validate_docs_versions to completion.

        We don't assert a specific exit code (the repo currently has
        legitimate warnings), only that the lint runs cleanly without
        crashing on the real files. Belt-and-suspenders alongside the
        pre-commit hook.
        """
        # The lint sets sys.exit(1) on errors; we accept both 0 and 1
        # but reject crashes / SystemExit(2+).
        monkeypatch.setattr(sys, "argv", ["validate_docs_versions"])
        # The default code path doesn't call sys.exit unless --ci is set.
        # Just running main() should complete without SystemExit on the
        # default path.
        try:
            mod.main()
        except SystemExit as e:
            # Acceptable codes: None / 0 / 1. Not 2+ (config error).
            assert e.code in (None, 0, 1), (
                f"unexpected exit code {e.code} from repo scan"
            )

    def test_repo_json_output_parseable(self, repo_json_baseline):
        """`--json` against the real repo must emit valid JSON with the
        expected top-level keys."""
        payload, _ = repo_json_baseline
        assert "source_of_truth" in payload
        assert "issues" in payload
        assert "summary" in payload
        assert "errors" in payload["summary"]
        assert "warnings" in payload["summary"]


class TestVersionSourceIsLoadBearing:
    """#1480 — losing a source of truth must be loud, not silent."""

    # The shape that actually happens for `tools`: a stray `v` the reader refuses.
    BAD = {"tools": ("DA_TOOLS_VERSION", "v9.9.9\n",
                     {"da-tools-version", "release-tag-version"}),
           "exporter": ("CHART_YAML", "apiVersion: v2\n", {"exporter-version"})}

    def test_the_table_covers_every_source(self):
        assert set(self.BAD) == set(mod._SSOT_SOURCE_ATTRS)

    @pytest.mark.parametrize("key", sorted(BAD))
    def test_an_unreadable_source_is_an_error_not_a_skip(
            self, key, tmp_path, monkeypatch, capsys, repo_json_baseline):
        """⛔ The exit code is compared with a control run on the same tree:
        a bare `rc != 0` would pass on any unrelated error."""
        before, _ = repo_json_baseline
        attr, body, dependants = self.BAD[key]
        bad = tmp_path / "source"
        bad.write_text(body, encoding="utf-8")
        monkeypatch.setattr(mod, attr, bad)
        monkeypatch.setattr(sys, "argv", ["validate_docs_versions", "--json", "--ci"])
        rc = emit_result(mod.main())  # #3216: run()'s step
        after = json.loads(capsys.readouterr().out)

        raised = [i for i in after["issues"] if i["check"].endswith("-version-source")]
        assert [(i["check"], i["severity"]) for i in raised] == [
            (f"{key}-version-source", "error")]
        # Checks that compare against it did not run on a guessed version.
        assert not [i for i in after["issues"] if i["check"] in dependants]
        lost = sum(i["check"] in dependants and i["severity"] == "error"
                   for i in before["issues"])
        assert after["summary"]["errors"] == before["summary"]["errors"] - lost + 1
        assert rc not in (0, None)

    def test_readable_sources_raise_no_such_error(self, repo_json_baseline):
        payload, _ = repo_json_baseline
        assert all(payload["source_of_truth"][k] for k in mod._SSOT_SOURCE_ATTRS)
        assert not [i for i in payload["issues"]
                    if i["check"].endswith("-version-source")]


# ============================================================
# check_release_tag_currency (TB-F1 class — release-tag forms)
# ============================================================


class TestFixDoesNotTurnTheGateOff:
    """#1483 — `--ci --fix` exited 0 no matter what.

    ⛔ The exit code is decided from the issues `_auto_fix` reports it
    actually repaired, never from a list of "fixable" check ids. Blind review
    killed the id-list version: `rule-pack-count` is a repairable id, but the
    repair only rewrites badge patterns, so the same id occurring in prose was
    dropped out of the exit-code decision AND out of the report — measured,
    `--ci` rc=1 and `--ci --fix` rc=0 with the message reading "0 error(s)".
    An id cannot answer "was this occurrence repaired"; only the repair can.
    """

    def test_ci_fix_exits_nonzero_when_an_unrepaired_error_stands(
            self, monkeypatch, capsys):
        """⛔ Must-fire, driving the real `main()` with a real unrepaired error.

        `_auto_fix` is stubbed to repair nothing, so the injected error is
        unrepaired by construction and no file is written.
        """
        injected = [mod.Issue("exporter-version", "error",
                              "docs/x.md", 0, "stale 2.6.0")]
        monkeypatch.setattr(mod, "_auto_fix", lambda *a, **k: [])
        monkeypatch.setattr(mod, "check_exporter_version",
                            lambda *a, **k: injected)
        monkeypatch.setattr(sys, "argv",
                            ["validate_docs_versions", "--ci", "--fix"])
        with pytest.raises(SystemExit) as exc:
            mod.main()
        out = capsys.readouterr().out
        assert exc.value.code != 0, out
        assert "exporter-version" in out, (
            "the error that kept the exit non-zero was never printed:\n%s" % out)

    def test_ci_fix_exits_zero_when_the_error_really_was_repaired(
            self, monkeypatch, capsys):
        """⛔ Must-not-fire: an error `_auto_fix` DID repair must not fail.

        ⚠️ The injected issue is returned by the stubbed `_auto_fix` as
        repaired — that is the whole distinction this change rests on, and
        the reason the exit code is not derived from check ids. Without this
        control the change could simply have made `--ci --fix` always fail.
        """
        repaired = [mod.Issue("bilingual-count", "error", "README.md", 0,
                              "count drift that --fix repairs")]
        monkeypatch.setattr(mod, "_auto_fix", lambda *a, **k: list(repaired))
        monkeypatch.setattr(mod, "check_bilingual_badge",
                            lambda *a, **k: list(repaired))
        monkeypatch.setattr(sys, "argv",
                            ["validate_docs_versions", "--ci", "--fix"])
        code = None
        try:
            mod.main()
        except SystemExit as exc:
            code = exc.code
        out = capsys.readouterr().out
        # ⚠️ Only assert about the injected issue. Asserting `code == 0`
        # outright couples this test to the repository being free of every
        # other unrepaired error — blind review demonstrated that by adding
        # one ordinary doc and turning this control red for an unrelated
        # reason.
        assert "bilingual-count" not in out.split("still standing")[-1], (
            "a repaired issue must not be listed as still standing:\n%s" % out)

    def test_auto_fix_reports_only_what_it_really_repaired(
            self, tmp_path, monkeypatch):
        """⛔ Drives the real `_auto_fix`, not a stub.

        The exit-code decision now trusts `_auto_fix`'s return value, so that
        value has to be earned. Mutation showed the gap: making `_auto_fix`
        append every issue it looked at — repaired or not — left every test
        green, because all of them stubbed it out.

        Two issues here: one whose pattern is present (repairable) and one
        whose pattern is absent from the file (nothing to rewrite). Only the
        first may come back.
        """
        f = tmp_path / "README.md"
        f.write_text("badge bilingual-1%20pairs here\n", encoding="utf-8")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        repairable = mod.Issue("bilingual-count", "error", "README.md", 0, "x")
        untouched = mod.Issue("rule-pack-count", "error", "README.md", 0, "y")
        got = mod._auto_fix([repairable, untouched], 96,
                            {"pack_count": 16, "alert": 161})
        assert got == [repairable], (
            "_auto_fix must return the issues it actually repaired, not the "
            "ones it merely considered: %s" % [i.check for i in got])
        assert "bilingual-96%20pairs" in f.read_text(encoding="utf-8")

    def test_a_second_repair_does_not_revert_the_first(
            self, tmp_path, monkeypatch):
        """⛔ Two issues, one file — the stale-cache bug.

        `_read_cached` is never invalidated on write, so the second issue on
        a file used to read the pre-repair text and write it back, silently
        undoing the first repair while printing `Fixed` for both. Mutation
        confirmed nothing covered this: reverting the fresh read left every
        test green.
        """
        f = tmp_path / "README.md"
        f.write_text("bilingual-1%20pairs and rule%20packs-99- badges\n",
                     encoding="utf-8")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        # Warm the cache the way a real run does, before any repair.
        mod._read_cached(f)
        got = mod._auto_fix(
            [mod.Issue("bilingual-count", "error", "README.md", 0, "x"),
             mod.Issue("rule-pack-count", "error", "README.md", 0, "y")],
            96, {"pack_count": 16, "alert": 161})
        text = f.read_text(encoding="utf-8")
        assert len(got) == 2, [i.check for i in got]
        assert "bilingual-96%20pairs" in text, (
            "the first repair was reverted by the second:\n%s" % text)
        assert "rule%20packs-16-" in text, text

    def test_a_new_tool_subdirectory_cannot_be_dropped_in_silence(self):
        """⛔ The tuple is the documented scope, so drift must be loud.

        Adding `scripts/tools/<new>/` with tools in it would otherwise lower
        the count with nothing going red — the same shape as the bug this
        cohort is about. A directory holding an `__init__.py` is a package,
        i.e. library code the count has never included (`dx/custom_alerts/`
        is the live example: three modules, no `main()` in any of them).

        ⚠️ Residual, disclosed rather than papered over: a package
        directory that really does hold tools still passes this in silence.
        Classifying by `__init__.py` is the repo's own convention, not a
        proof, and no check here can tell a library from a tool.
        """
        assert _unlisted_tool_subdirs(
            REPO_ROOT / "scripts" / "tools",
            _toolcount.COUNT_SUBDIRS) == []

    def test_the_subdirectory_tripwire_actually_fires(self, tmp_path):
        """Must-fire control for the test above.

        A tripwire that never fires and a tree that never drifts look
        identical from the assertion alone.
        """
        (tmp_path / "ops").mkdir()
        (tmp_path / "ops" / "a.py").write_text("", encoding="utf-8")
        pkg = tmp_path / "shared"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "helper.py").write_text("", encoding="utf-8")
        newdir = tmp_path / "release"
        newdir.mkdir()
        (newdir / "cut_release.py").write_text("", encoding="utf-8")

        assert _unlisted_tool_subdirs(tmp_path, ("ops",)) == ["release"], (
            "the tripwire missed a new non-package tool directory")
        assert _unlisted_tool_subdirs(tmp_path, ("ops", "release")) == [], (
            "the tripwire fires on a directory that is listed")

    def test_the_cache_does_not_outlive_the_write(self, tmp_path, monkeypatch):
        """A repaired file must not leave pre-repair text in the cache."""
        f = tmp_path / "README.md"
        _write(f, "badge bilingual-94%20pairs here\n")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        mod._read_cached(f)
        mod._auto_fix(
            [mod.Issue("bilingual-count", "error", "README.md", 0, "x")],
            96, {"pack_count": 16, "alert": 161})
        assert "bilingual-96%20pairs" in mod._read_cached(f), (
            "the cache still holds the pre-repair text after a write")


_AUDIT_DRIVER = '''\
import json, os, runpy, sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
GATE = ROOT / "scripts" / "tools" / "lint" / "validate_docs_versions.py"
OUT = Path(sys.argv[2])
SKIP = ("__pycache__/", ".venv/", "node_modules/", "site-packages/")

opened = set()


def _hook(event, args):
    if event != "open" or not args:
        return
    target = args[0]
    if not isinstance(target, (str, bytes, os.PathLike)):
        return
    try:
        rel = Path(os.fsdecode(target)).resolve().relative_to(ROOT).as_posix()
    except (ValueError, OSError):
        return
    if not any(part in rel for part in SKIP):
        opened.add(rel)


sys.addaudithook(_hook)
# What `python scripts/tools/lint/validate_docs_versions.py` gives it: the
# script's own directory as sys.path[0]. runpy does not do that for us, and
# without it the gate cannot import `_version_patterns`.
sys.path.insert(0, str(GATE.parent))
sys.argv = [str(GATE), "--ci"]
_stdout = sys.stdout
sys.stdout = open(os.devnull, "w", encoding="utf-8")
try:
    runpy.run_path(str(GATE), run_name="__main__")
except SystemExit:
    pass
finally:
    sys.stdout.close()
    sys.stdout = _stdout

modules = set()
for _mod in list(sys.modules.values()):
    origin = getattr(_mod, "__file__", None)
    if not origin:
        continue
    try:
        rel = Path(origin).resolve().relative_to(ROOT).as_posix()
    except (ValueError, OSError):
        continue
    if not any(part in rel for part in SKIP):
        modules.add(rel)
modules.add(GATE.relative_to(ROOT).as_posix())

OUT.write_text(json.dumps({"opened": sorted(opened),
                           "modules": sorted(modules)}), encoding="utf-8")
'''


class TestTheHookFiresOnEverythingTheGateReads:
    """#1508 — `files:` decides whether this gate runs at all.

    With `pass_filenames: false` the pattern is not a scan scope; it is the
    trigger. Anything the tool reads that the pattern does not match gives a
    commit touching only that file no local signal whatsoever.

    ⛔ The input set is MEASURED, not listed: an audit hook records what the
    process really opens, and `sys.modules` records what it really imported.
    A hand-written list here would be a second declaration of the same thing
    and would drift out the same way the pattern did — measured on
    `5b7f6c35`, the shipped pattern missed 25 data inputs (`.json` 16,
    `.yml` 8, `VERSION` 1) plus all 6 of its own modules.

    ⚠️ Honest boundaries. (a) This sees files the gate OPENS. Inputs it only
    stats or globs by name — `scripts/tools/**/*.py`, counted but never read —
    are outside it, and deliberately so: a tool count moving is already the
    business of `tool-map-check`, and matching every Python file here would
    turn this into a hook that runs on every commit in the repository.
    (b) A coverage assertion is satisfied by any pattern wide enough, so
    `test_the_coverage_check_can_actually_fail` pins one path the pattern must
    NOT match. Measured: `files: .*` turns that test red. What is left
    unguarded is the band in between — a pattern wider than it needs to be but
    still not matching an unrelated tool — because an over-wide trigger costs
    time and nothing else, whereas the failure this exists for is silent.
    """

    @staticmethod
    def _hook_pattern():
        cfg = load_precommit(REPO_ROOT / ".pre-commit-config.yaml")
        hooks = [h for repo in cfg["repos"] for h in repo["hooks"]
                 if h["id"] == "version-consistency"]
        assert len(hooks) == 1, "hook id moved or was duplicated"
        assert hooks[0].get("pass_filenames") is False, (
            "this test assumes `files:` is a trigger, not a scan scope")
        return re.compile(hooks[0]["files"])

    @staticmethod
    def _measure(tmp_path):
        driver = tmp_path / "audit_driver.py"
        driver.write_text(_AUDIT_DRIVER, encoding="utf-8")
        out = tmp_path / "inputs.json"
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(driver), str(REPO_ROOT), str(out)],
            capture_output=True, timeout=600)
        assert out.exists(), (
            "the audit driver produced nothing — measure the measurer before "
            "believing an empty result:\n%s"
            % proc.stderr.decode("utf-8", "replace")[-2000:])
        return json.loads(out.read_text(encoding="utf-8"))

    @pytest.fixture(scope="class")
    def measured(self, tmp_path_factory):
        """One audit run shared by the three tests below.

        The measurement is a pure function of the checkout (the driver only
        reads), and each run walks the whole tree — measured at ~5s per run
        on a quiet host, 3× per file before this fixture existed. Class
        scope keeps the three assertions independent while paying once.
        """
        return self._measure(tmp_path_factory.mktemp("audit"))

    def test_the_measurement_itself_is_not_empty(self, measured):
        """⛔ Positive control. A broken driver reports nothing to cover.

        Without this, deleting the audit hook, resolving paths wrongly, or
        having `runpy` fail early all look identical to "the pattern already
        covers everything".
        """
        opened, modules = measured["opened"], measured["modules"]
        assert len(opened) >= 100, (
            "only %d files recorded — the driver, not the tree, is the "
            "likely explanation: %s" % (len(opened), opened[:20]))
        for expected in ("components/da-tools/app/VERSION",
                         "helm/threshold-exporter/Chart.yaml",
                         "mkdocs.yml"):
            assert expected in opened, (expected, len(opened))
        # #5041: the gate reads no AI file — AI and product files are one-way.
        for ai_file in ("AGENTS.md", "CLAUDE.md"):
            assert ai_file not in opened, ai_file
        assert "scripts/tools/lint/validate_docs_versions.py" in modules, modules
        assert "scripts/tools/lint/_version_patterns.py" in modules, modules

        # ⛔ A count floor measures how much came back, not whether the walk
        # still reaches. Blind review demonstrated the difference: turning the
        # gate's `rglob` into `glob` leaves every one of the names above
        # in place and `len(opened)` still over 100, while the corpus behind
        # the coverage claim below collapses to a fraction of the tree.
        #
        # Nesting is the property that dies, so nesting is what is asserted.
        #
        # ⛔ No absolute counts in this comment, on purpose. Two earlier
        # revisions carried them and both went stale within days — once
        # because a number was mis-transcribed, once because a reader read two
        # DIFFERENT populations (this driver's `opened`, which records every
        # file the tool opens, and `_collect_scannable_files()`, which is
        # extension-filtered) as a contradiction because they sat next to each
        # other unlabelled. The floors were picked against a measured
        # flat-walk baseline, and both assertion messages print the live
        # numbers when they fire — so the current values are always one
        # failing run away and never rot here. ⚠️ The margin is not generous;
        # re-measure before assuming there is room.
        nested = [p for p in opened if p.count("/") >= 2]
        directories = {p.rsplit("/", 1)[0] for p in opened if "/" in p}
        assert len(nested) >= 100, (
            "only %d of %d recorded inputs are nested — the gate has stopped "
            "walking into subdirectories, and a coverage assertion made over "
            "what is left would be true of a fraction of the tree"
            % (len(nested), len(opened)))
        assert len(directories) >= 20, (
            "inputs come from only %d directories: %s"
            % (len(directories), sorted(directories)))

    def test_every_file_the_gate_opens_can_trigger_it(self, measured):
        """⛔ Must-fire: the pattern has to cover the measured input set."""
        pattern = self._hook_pattern()
        uncovered = sorted(p for p in measured["opened"]
                           if not pattern.search(p))
        assert uncovered == [], (
            "version-consistency reads these but its `files:` pattern does "
            "not fire on them, so a commit touching only one of them skips "
            "the gate entirely.\n⛔ Widen `files:` — do NOT make the tool "
            "stop reading them; those reads are what the gate is for.\n"
            "%s" % uncovered)

    def test_editing_the_gate_itself_can_trigger_it(self, measured):
        """⛔ Editing the reader changes what the gate decides.

        Without this, the commit that edits the reader never runs it once
        before landing. The closure is measured from `sys.modules`, so a
        helper split out of the gate is covered on the day it lands.

        ⚠️ This is a smoke test, not the enforcement: the gate's own tests run
        in CI on every PR (Python Tests is not path-gated). What is missing
        without it is the LOCAL run.

        ⛔ ERRATA — an earlier revision of this docstring said the reader
        "was changed by a commit that touched no `.md` at all", citing #1480.
        False: `abe27478` touched 11 `.md` files and never touched the reader.
        #1480 was a fail-open (source re-spelled, two consumers skipped in
        silence behind `if "platform" in versions`), repaired by #1493.

        ⚠️ The two bad repairs this failure invites — moving the helper back
        into a covered file, or dropping the import — are deliberately NOT
        named in the failure message. Both make it green by shrinking the
        gate, and the second is invisible here by construction (a module that
        is not imported is not in the closure). Naming them in a message read
        by someone racing to green would be handing out the recipe; naming
        them here, where the guard is designed rather than satisfied, is not.
        """
        pattern = self._hook_pattern()
        modules = measured["modules"]
        uncovered = sorted(p for p in modules if not pattern.search(p))
        assert uncovered == [], (
            "the gate imports these, so editing them changes what it decides "
            "— yet none of them makes it run.\n"
            "⛔ Add the path to `files:` in .pre-commit-config.yaml.\n"
            "⚠️ Known shape: the `_lib_.*` branch only reaches "
            "`scripts/tools/` itself, so a helper under `scripts/tools/lint/` "
            "needs its own path here even if it is named `_lib_*`.\n"
            "%s" % uncovered)

    def test_the_coverage_check_can_actually_fail(self):
        """⛔ Positive control for the comparison, not for the measurement.

        `uncovered == []` is satisfied by any pattern-plus-input pair where
        the pattern is wide enough — including a pattern that is wide because
        the input list is empty. This feeds the SHIPPED pattern a file it must
        not match, so the assertion above is known to have teeth.
        """
        pattern = self._hook_pattern()
        assert not pattern.search("scripts/tools/ops/scaffold_tenant.py"), (
            "the pattern matches an unrelated tool — it has been widened past "
            "the point where the coverage assertion means anything")
        assert pattern.search("components/da-tools/app/VERSION")
        assert pattern.search("mkdocs.yml")


class TestFixDoesNotSwitchOffJson:
    """#1506 — `--fix` used to make `--json` inert.

    The repair branch was its own exit (repair, print, `return`) sitting ahead
    of the only block that reads `args.json`, so `--ci --fix --json` printed
    `🔧 Fixed …` prose and a caller parsing it got a decode error on line 1.
    #1483 repaired the exit-code half of that same early return; the format
    half survived because the two halves are decided in two different places.

    ⚠️ These drive the real `main()` and assert on `json.loads`, so a
    reintroduced early return fails them regardless of how it is spelled —
    the assertion is about the output being a document, not about control
    flow. The check functions are stubbed so no repository file is written.
    """

    @staticmethod
    def _run(monkeypatch, capsys, argv, issues, repaired):
        """Drive `main()` with a fixed issue set; return (exit_code, stdout)."""
        monkeypatch.setattr(mod, "_auto_fix", lambda *a, **k: list(repaired))
        monkeypatch.setattr(mod, "check_exporter_version",
                            lambda *a, **k: list(issues))
        for name in _checks_called_by_main() - {"check_exporter_version"}:
            monkeypatch.setattr(mod, name, lambda *a, **k: [])
        monkeypatch.setattr(sys, "argv", ["validate_docs_versions", *argv])
        code = 0
        try:
            rc = emit_result(mod.main())  # #3216: run()'s step under --json
            code = 0 if rc is None else rc
        except SystemExit as exc:
            code = exc.code
        return code, capsys.readouterr().out

    def test_fix_and_json_together_still_emit_one_json_document(
            self, monkeypatch, capsys):
        """⛔ Must-fire on the defect: the whole of stdout has to parse."""
        repaired = [mod.Issue("bilingual-count", "warn", "README.md", 0, "x")]
        code, out = self._run(monkeypatch, capsys,
                              ["--ci", "--fix", "--json"], repaired, repaired)
        doc = json.loads(out)  # the regression: this raised before #1506
        assert code == 0, out
        assert [i["check"] for i in doc["repaired"]] == ["bilingual-count"], doc
        assert doc["issues"] == [], (
            "a repaired issue must not also be reported as standing: %s" % doc)
        assert doc["summary"]["repaired"] == 1, doc

    def test_json_survives_the_failing_path_too(self, monkeypatch, capsys):
        """⛔ The path most likely to regress: `--fix` leaves a real error.

        An unrepaired error has to keep the exit code non-zero AND still be
        described by a parseable document — a fix that emitted JSON only on
        the happy path would leave every failing CI run unparseable.
        """
        standing = [mod.Issue("exporter-version", "error",
                              "docs/x.md", 0, "stale 2.6.0")]
        code, out = self._run(monkeypatch, capsys,
                              ["--ci", "--fix", "--json"], standing, [])
        doc = json.loads(out)
        assert code != 0, out
        assert doc["summary"]["errors"] == 1, doc
        assert [i["check"] for i in doc["issues"]] == ["exporter-version"]

    def test_fix_without_json_still_speaks_prose(self, monkeypatch, capsys):
        """⚠️ Must-not-fire control against over-correcting into silence.

        The obvious way to make `--json` clean is to stop printing during
        repair. Without this, `--fix` alone could go mute and every assertion
        above would still pass.
        """
        standing = [mod.Issue("exporter-version", "error",
                              "docs/x.md", 0, "stale 2.6.0")]
        repaired = [mod.Issue("bilingual-count", "warn", "README.md", 0, "x")]
        code, out = self._run(monkeypatch, capsys, ["--ci", "--fix"],
                              standing + repaired, repaired)
        assert code != 0, out
        assert "Auto-fixed 1 issue(s)" in out, out
        assert "still standing" in out, out
        assert "exporter-version" in out, out

    def test_auto_fix_quiet_writes_the_file_but_prints_nothing(
            self, tmp_path, monkeypatch, capsys):
        """⛔ `quiet` must suppress only the prose, never the repair itself.

        A `quiet` that also skipped the write would make the JSON document
        describe a repair that did not happen.
        """
        f = tmp_path / "README.md"
        _write(f, "badge bilingual-1%20pairs here\n")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        issue = mod.Issue("bilingual-count", "warn", "README.md", 0, "x")
        got = mod._auto_fix([issue], 96, {"pack_count": 16, "alert": 161},
                            quiet=True)
        assert got == [issue]
        assert "bilingual-96%20pairs" in f.read_text(encoding="utf-8"), (
            "quiet suppressed the repair, not just the message")
        assert capsys.readouterr().out == "", (
            "quiet must print nothing; anything ahead of the JSON document "
            "makes it unparseable")

    def test_not_quiet_still_prints_the_repair_line(
            self, tmp_path, monkeypatch, capsys):
        """⚠️ Paired control: the default must keep the human-facing line."""
        f = tmp_path / "README.md"
        _write(f, "badge bilingual-1%20pairs here\n")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        mod._auto_fix([mod.Issue("bilingual-count", "warn", "README.md", 0, "x")],
                      96, {"pack_count": 16, "alert": 161})
        assert "Fixed bilingual-count" in capsys.readouterr().out


class TestCheckReleaseTagCurrency:
    """Pins the release-tag currency check added after #141 Track B / TB-F1:
    stale `tools/v2.7.0` install examples drifted because the old bump tool's bold-only
    rewrite + the image-tag-only checks left the release-tag form unguarded."""

    def _scan(self, tmp_path, monkeypatch, body, tools="2.8.0", exporter="2.8.0"):
        docs = tmp_path / "docs"
        docs.mkdir()
        _write(docs / "install.md", body)
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "ROOT_FILES", ())
        mod._FILE_CACHE.clear()
        mod._RGLOB_CACHE.clear()
        mod._CONTENT_CACHE.clear()
        return mod.check_release_tag_currency(tools, exporter)

    def test_flags_stale_tools_release_tag(self, tmp_path, monkeypatch):
        issues = self._scan(tmp_path, monkeypatch, "TAG=tools/v2.7.0    # pin\n")
        assert len(issues) == 1
        assert issues[0].check == "release-tag-version"
        assert "tools/v2.7.0" in issues[0].message

    def test_flags_stale_da_binary_version_output(self, tmp_path, monkeypatch):
        issues = self._scan(tmp_path, monkeypatch,
                            "da-guard --version    # should print da-guard v2.7.0\n")
        assert len(issues) == 1
        assert "v2.7.0" in issues[0].message

    def test_flags_stale_set_image_tag(self, tmp_path, monkeypatch):
        issues = self._scan(tmp_path, monkeypatch, "  --set image.tag=v2.7.0 \\\n")
        assert len(issues) == 1
        assert "image.tag" in issues[0].message

    def test_passes_current_versions(self, tmp_path, monkeypatch):
        body = ("TAG=tools/v2.8.0\nda-guard v2.8.0\n  --set image.tag=v2.8.0 \\\n")
        assert self._scan(tmp_path, monkeypatch, body) == []

    def test_skips_historical_marker_line(self, tmp_path, monkeypatch):
        # "older releases (≤ tools/v2.7.0)" is a deliberate past-version cite.
        body = "> Older releases (≤ `tools/v2.7.0`) only ship the Docker path.\n"
        assert self._scan(tmp_path, monkeypatch, body) == []

    def test_respects_inline_ignore(self, tmp_path, monkeypatch):
        body = "TAG=tools/v2.7.0  # version-currency-ignore: pinned on purpose\n"
        assert self._scan(tmp_path, monkeypatch, body) == []

    def test_set_image_tag_unchecked_without_exporter(self, tmp_path, monkeypatch):
        # When exporter version can't be resolved, the --set image.tag spec is
        # skipped (tools-line checks still run).
        issues = self._scan(tmp_path, monkeypatch,
                            "  --set image.tag=v2.7.0 \\\n", exporter=None)
        assert issues == []


class TestCheckImageTagVPrefix:
    """Pins the v-prefix check across all 4 component images. tenant-api /
    da-portal were added after #682 (Option X): a no-v `tenant-api:2.7.0` had
    drifted uncaught in a shipped k8s manifest because the pattern previously
    only recognised da-tools / threshold-exporter."""

    def _scan(self, tmp_path, monkeypatch, body):
        docs = tmp_path / "docs"
        docs.mkdir()
        _write(docs / "deploy.md", body)
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "ROOT_FILES", ())
        mod._FILE_CACHE.clear()
        mod._RGLOB_CACHE.clear()
        mod._CONTENT_CACHE.clear()
        return mod.check_image_tag_v_prefix()

    def test_flags_tenant_api_missing_v(self, tmp_path, monkeypatch):
        issues = self._scan(tmp_path, monkeypatch,
                            "    image: ghcr.io/vencil/tenant-api:2.7.0\n")
        assert len(issues) == 1
        assert issues[0].check == "image-tag-v-prefix"
        assert "tenant-api:2.7.0" in issues[0].message
        assert "tenant-api:v2.7.0" in issues[0].message

    def test_flags_da_portal_missing_v(self, tmp_path, monkeypatch):
        issues = self._scan(tmp_path, monkeypatch,
                            "  ghcr.io/vencil/da-portal:2.8.0\n")
        assert len(issues) == 1
        assert "da-portal:2.8.0" in issues[0].message
        assert "da-portal:v2.8.0" in issues[0].message

    def test_v_prefixed_passes(self, tmp_path, monkeypatch):
        body = ("image: ghcr.io/vencil/tenant-api:v2.7.0\n"
                "image: ghcr.io/vencil/da-portal:v2.8.0\n")
        assert self._scan(tmp_path, monkeypatch, body) == []

    def test_oci_chart_ref_not_flagged(self, tmp_path, monkeypatch):
        # OCI *chart* refs legitimately use bare SemVer (no v-prefix).
        body = "helm pull oci://ghcr.io/vencil/charts/da-portal:2.8.0\n"
        assert self._scan(tmp_path, monkeypatch, body) == []


class TestNoPageVersion:
    """A page's front matter names no version (ADR-504)."""

    @pytest.fixture
    def tree(self, tmp_path, monkeypatch):
        for name in ("REPO_ROOT", "DOCS_DIR", "RULE_PACKS_DIR"):
            sub = {"REPO_ROOT": "", "DOCS_DIR": "docs", "RULE_PACKS_DIR": "rule-packs"}[name]
            monkeypatch.setattr(mod, name, tmp_path / sub)
        for cache in (mod._RGLOB_CACHE, mod._CONTENT_CACHE):
            cache.clear()
        yield tmp_path
        for cache in (mod._RGLOB_CACHE, mod._CONTENT_CACHE):
            cache.clear()

    @pytest.mark.parametrize("rel", ["docs/sub/deep/a.md", "rule-packs/README.md",
                                     "tools/portal/src/x/y.jsx", "README.md"])
    def test_a_version_in_front_matter_is_an_error(self, tree, rel):
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        _write(tree / rel, "---\ntitle: t\nversion: v2.9.0\n---\nbody\n")
        issues = mod.check_no_page_version()
        assert [(Path(i.file).as_posix(), i.line, i.severity) for i in issues] == [
            (rel, 3, "error")]

    def test_a_version_below_the_front_matter_is_not(self, tree):
        """ADR-504 shows a chart's `version:` line in its text."""
        (tree / "docs").mkdir()
        _write(tree / "docs" / "a.md", "---\ntitle: t\n---\nversion: 1.0.0\n")
        _write(tree / "docs" / "b.md", "version: 1.0.0\n")
        assert mod.check_no_page_version() == []


class TestBilingualNumbersReadsRealCounts:
    """#1505 — this detector had ZERO tests, and the mutation proved it.

    ⛔ Measured on `a807a41c` before this class existed: replacing the whole
    body of `check_bilingual_number_consistency` with `return []` left the
    module at **99 passed**. Nothing looked at its output, so the four
    permanent false warnings it emitted could neither be fixed nor removed
    without the change being invisible to CI.

    ⚠️ The tests below assert BEHAVIOUR, not the regex text. A test that
    pinned the pattern string would go green for any rewrite that kept the
    characters and red for any that kept the meaning.
    """

    @staticmethod
    def _pair(tmp_path, monkeypatch, zh_body, en_body, name="doc.md"):
        """One synthetic bilingual pair, with the module pointed at it."""
        docs = tmp_path / "docs"
        docs.mkdir(parents=True, exist_ok=True)
        (docs / name).write_text(zh_body, encoding="utf-8")
        (docs / name.replace(".md", ".en.md")).write_text(en_body, encoding="utf-8")
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        mod._RGLOB_CACHE.clear()
        mod._CONTENT_CACHE.clear()
        return docs

    @staticmethod
    def _checks(issues):
        return [i.check for i in issues]

    def test_the_detector_reports_something_at_all(self, tmp_path, monkeypatch):
        """⛔ Anti-noop. `return []` in the checker must turn this red.

        Every other test here asserts that some particular text does NOT
        fire; all of them are satisfied by a detector that never fires. This
        one is the reason the rest mean anything.
        """
        self._pair(tmp_path, monkeypatch,
                   "本 pack 提供 8 alerts。\n", "This pack ships 9 alerts.\n")
        assert self._checks(mod.check_bilingual_number_consistency()) == [
            "bilingual-numbers"], "the detector is silent on a real drift"

    def test_a_real_alert_count_drift_is_caught(self, tmp_path, monkeypatch):
        """The property the check exists for: same sentence, different count."""
        self._pair(tmp_path, monkeypatch,
                   "MariaDB（8 alerts）、PostgreSQL（9 alerts）\n",
                   "`rule-pack-mariadb.yaml` — 8 alerts\n"
                   "`rule-pack-postgresql.yaml` — 11 alerts\n")
        found = mod.check_bilingual_number_consistency()
        assert [i.check for i in found] == ["bilingual-numbers"]
        assert "9" in found[0].message and "11" in found[0].message

    def test_matching_counts_do_not_fire(self, tmp_path, monkeypatch):
        """⚠️ Must-not-fire control against a check that always fires."""
        self._pair(tmp_path, monkeypatch,
                   "MariaDB（8 alerts）\n", "mariadb — 8 alerts\n")
        assert mod.check_bilingual_number_consistency() == []

    # -- the three narrowings, each with the shipped text that motivated it --

    def test_section_numbers_are_not_counts(self, tmp_path, monkeypatch):
        """`### 1.2 Alerts don't fire` — an English heading with a plural noun.

        Shipped text: a bilingual runbook pair, since removed.
        ⚠️ Named without a full path on purpose: `verify_diff`
        scans docstrings for paths, and one here would make editing that
        document select this ~100-second module, which never reads it.
        ⚠️ That pair WAS a MISMATCH before the narrowing, but not because
        of the heading: `### 1.2 Alert(s)` matched both halves and
        cancelled out. The zh-only `v1 alertname` drove it. Measured,
        removing this lookbehind alone clears no warning at all — it turns
        one SILENT cell into a ONESIDED one, which is equally silent. This
        guard buys precision, not a red light.
        """
        # ⛔ The two halves carry DIFFERENT section numbers on purpose.
        # With matching numbers the cell would be AGREE, and AGREE is as
        # silent as SILENT -- the assertion would hold whether or not the
        # guard existed, which is exactly what the mutation battery caught
        # it doing. Measured: with `(?<![\\d.])` removed this pair reports
        # zh=['2'] vs en=['3'].
        self._pair(tmp_path, monkeypatch,
                   "### 1.2 Alerts \u6c92 fire\\n",
                   "### 1.3 Alerts don't fire\\n")
        assert mod.check_bilingual_number_consistency() == []

    def test_promql_alerts_selector_is_not_a_count(self, tmp_path, monkeypatch):
        """`ALERTS{}` is a series selector.

        Shipped text: a since-removed migration playbook.
        ⛔ The exception must hold on BOTH halves — an earlier attempt hung it
        on the English side only and manufactured a one-sided regression.
        """
        self._pair(tmp_path, monkeypatch,
                   "忘 Phase 2 ALERTS{} cardinality\n",
                   "forgot Phase 2 ALERTS{} cardinality; 7 alerts fire\n")
        assert mod.check_bilingual_number_consistency() == []

    def test_version_and_identifier_shapes_are_not_counts(self, tmp_path, monkeypatch):
        """`v2 alertname`, `v2.9.0 alert-quality`, `:9093 alertname=`.

        Shipped text: three pages, two of them since removed. All three were AGREE-by-coincidence or
        MISMATCH cells before the narrowing.
        """
        self._pair(tmp_path, monkeypatch,
                   "確認 v2 alertname 也在清單上\n"
                   "da-tools:v2.9.0 alert-quality\n"
                   "alertmanager>:9093 alertname=SyntheticProbe\n",
                   "confirm the v2 alertname is on the list\n"
                   "da-tools:v2.9.0 alert-quality\n"
                   "ADR-106 Alerting-Plane; :9093 alertname=SyntheticProbe\n")
        assert mod.check_bilingual_number_consistency() == []

    def test_the_plural_noun_requirement_is_what_does_the_work(
            self, tmp_path, monkeypatch):
        """⛔ Pins the narrowing itself, not the spelling.

        A singular `Alert` next to a number is prose, not a count. If someone
        widens the noun back to bare `Alert`, the shipped section headings
        start firing again and this turns red.
        """
        # ⛔ Different part numbers on the two halves, for the same reason
        # as the section-number test: an identical pair is AGREE, which is
        # silent, so the assertion would survive the noun being widened.
        # Measured: widened to `alerts?` this pair reports zh=['3'] vs
        # en=['4'].
        self._pair(tmp_path, monkeypatch,
                   "# Part 3 Alert Rule\uff08\u53ea\u6bd4\u8f03\u5169\u7d44\uff09\\n",
                   "# Part 4 Alert Rule (compares two vectors)\\n")
        assert mod.check_bilingual_number_consistency() == []

    def test_alert_rules_spelling_still_counts(self, tmp_path, monkeypatch):
        """`N alert rules` is the same claim as `N alerts` and must be read.

        ⚠️ Guards against narrowing to `alerts` alone: the shipped phrasing
        varies and the check should not depend on which one an author picked.
        """
        self._pair(tmp_path, monkeypatch,
                   "本版出貨 40 alert rules。\n", "This release ships 41 alert rules.\n")
        assert self._checks(mod.check_bilingual_number_consistency()) == [
            "bilingual-numbers"]

    def test_a_chinese_measure_word_count_is_read(self, tmp_path, monkeypatch):
        """The Chinese half writes `N 條 alert`; that is the same claim.

        ⛔ Without the `[個條支]` branch the Chinese side is the EMPTY set on
        every such line, and a check that needs BOTH halves cannot speak.
        Measured on the shipped tree: injecting a real drift into the Chinese
        half of the cli-reference pair produced zero warnings under both the
        old pattern and the narrowed one. The sister `Rule Pack count`
        pattern has carried the same `個?` since long before this.
        """
        self._pair(tmp_path, monkeypatch,
                   "`rule-packs/` 的 122 條 alert 全都帶 label\n",
                   "all 130 alerts in `rule-packs/` carry the label\n")
        assert self._checks(mod.check_bilingual_number_consistency()) == [
            "bilingual-numbers"], "the Chinese measure-word count was not read"

    def test_the_measure_word_is_required_not_optional(
            self, tmp_path, monkeypatch):
        """⛔ Pins WHY that branch demands a measure word.

        Making `[個條支]` optional would re-admit bare `N alert`, and the
        shipped corpus is full of `v2 alert` / `v2.9.0 alert-quality`.
        Different version numbers on the two halves would then be reported
        as a count drift — exactly the noise this narrowing removed.
        """
        self._pair(tmp_path, monkeypatch,
                   "確認 v2 alert 也在清單上\n",
                   "confirm the v3 alert is on the list\n")
        assert mod.check_bilingual_number_consistency() == []

    def test_the_root_readme_alias_is_not_compared_twice(self):
        """`docs/README-root.*` are symlinks to the root READMEs.

        ⛔ The checker adds the root README pair explicitly, so without this
        skip the same document is compared twice — and the second comparison
        is platform-dependent: a checkout without symlink support reads a
        12-byte path string, CI reads the real file. Nine other places in the
        repo already treat these two as aliases; this loop was the one reader
        that never learned it.
        ⚠️ Asserts membership rather than a cell count: the census differs by
        platform, which is precisely the thing being removed.
        """
        assert "README-root.md" in mod.SKIP_BILINGUAL_NUMBER_FILES, (
            "the root-README alias would be compared twice, and the second "
            "comparison reads different bytes on Windows than on CI")

    def test_one_sided_counts_stay_silent(self, tmp_path, monkeypatch):
        """⚠️ Disclosed boundary, pinned so it cannot change by accident.

        A count present in one language only is NOT reported.
        ⛔ An earlier revision of this docstring justified that by claiming
        the four one-sided cells were "a real asymmetry in the prose".
        Blind review disproved it: every one of those Chinese halves stated
        the same number with a measure word (`122 條 alert`), which the
        pattern could not read. The measure-word branch now covers two of
        them; the other two put a modifier between the measure word and the
        noun and stay silent by choice, not by accident.
        ⚠️ So this pins the CONSUMER's contract — one half matching is not a
        comparison — and must not be read as "nothing there to find".
        """
        self._pair(tmp_path, monkeypatch,
                   "這一節沒有計數。\n", "Measured: all 122 alerts in rule-packs/.\n")
        assert mod.check_bilingual_number_consistency() == []


class TestRulePackCountBadgesAndProse:
    """#1613 — badges are checked and repaired the same way; prose carries no
    Rule Pack count at all.

    Before: the checker read prose AND badges with `re.IGNORECASE`, while the
    repair rewrote two badge patterns WITHOUT it. A prose count or an
    upper-case badge was an error `--fix` could never clear. Prose now has its
    own id, and the fix for it is to reword, not to write a new number.
    """

    COUNTS = {"pack_count": 16, "alert": 161}

    def _doc(self, tmp_path, monkeypatch, text):
        docs = tmp_path / "docs"
        docs.mkdir(exist_ok=True)
        _write(docs / "page.md", text)
        monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(mod, "DOCS_DIR", docs)
        monkeypatch.setattr(mod, "RULE_PACK_COUNT_CHECK_FILES", [])
        mod._RGLOB_CACHE.clear()
        mod._CONTENT_CACHE.clear()
        return docs / "page.md"

    def test_checker_and_repair_agree_on_case(self, tmp_path, monkeypatch):
        """⛔ Must-fire then must-clear: an upper-case badge the checker
        reports is one `_auto_fix` rewrites."""
        page = self._doc(tmp_path, monkeypatch,
                         "![a](badge/Rule%20Packs-99-orange) "
                         "![b](badge/Alerts-1-red)\n")
        issues = mod.check_rule_pack_counts(self.COUNTS)
        assert [i.check for i in issues] == ["rule-pack-count"] * 2, issues
        got = mod._auto_fix(issues, 0, self.COUNTS)
        text = page.read_text(encoding="utf-8")
        assert len(got) == 2, [i.message for i in got]
        assert "Rule%20Packs-16-" in text and "Alerts-161-" in text, text
        mod._CONTENT_CACHE.clear()
        assert mod.check_rule_pack_counts(self.COUNTS) == []

    @pytest.mark.parametrize("line", [
        "平台預載 16 個 Rule Pack。",
        "The platform ships 16 Rule Packs.",
        "mount 16 Rule Pack ConfigMaps",
        "（共 99 個 rule pack）",
        "3 rule-pack source YAMLs",
    ])
    def test_any_prose_count_is_flagged_even_when_correct(
            self, tmp_path, monkeypatch, line):
        """⛔ Not compared with the real count: `16` is flagged too, because
        a correct number today is the one that goes stale next release."""
        self._doc(tmp_path, monkeypatch, line + "\n")
        issues = mod.check_rule_pack_counts(self.COUNTS)
        assert [i.check for i in issues] == ["rule-pack-count-prose"], issues
        assert issues[0].severity == "error"

    @pytest.mark.parametrize("line", [
        "### 4.4 Rule Pack 部署",
        "Q1 --> A[§4 Rule Pack on vmalert]",
        "v2.6.0 時累積到 14 個 rule-pack 缺 `tenant`",
        "每個 Rule Pack 透過 Projected Volume 掛載。",
        "![a](badge/rule%20packs-16-orange)",
    ])
    def test_non_counts_are_not_flagged(self, tmp_path, monkeypatch, line):
        """Must-not-fire: section numbers, a line citing a release, prose
        without a number, and a correct badge."""
        self._doc(tmp_path, monkeypatch, line + "\n")
        assert mod.check_rule_pack_counts(self.COUNTS) == []

    def test_prose_findings_are_not_reported_as_repaired(
            self, tmp_path, monkeypatch):
        """`--fix` must not claim a prose finding: rewording is a human's job,
        and a reported repair would drop the error out of `--ci --fix`."""
        page = self._doc(tmp_path, monkeypatch, "共 99 個 Rule Pack。\n")
        issues = mod.check_rule_pack_counts(self.COUNTS)
        assert mod._auto_fix(issues, 0, self.COUNTS) == []
        assert page.read_text(encoding="utf-8") == "共 99 個 Rule Pack。\n"


class TestEveryCheckStillReadsSomething:
    """#1611 — a check whose subject set is empty looks exactly like a pass.

    Three count checks (`adr-count`, `doc-file-count`, `scenario-count`) read
    zero sentences on the shipped tree for months, because #1407 removed the
    sentences from CLAUDE.md and nothing on the read side noticed. The write
    side (`sync_counts`) already fails closed on a rule that matches nothing;
    this is the read-side twin.

    Method: hand each check an impossible expected value, so every subject it
    reads becomes an Issue. Zero issues ⇒ zero subjects ⇒ a dead check.
    ⚠️ No `>= N` floor — subject counts rise and fall with the docs.
    """

    NEVER = "0.0.0-never"

    def _sentinel_calls(self, monkeypatch):
        return {
            "check_da_tools_version": lambda: mod.check_da_tools_version(self.NEVER),
            "check_exporter_version": lambda: mod.check_exporter_version(self.NEVER),
            "check_release_tag_currency":
                lambda: mod.check_release_tag_currency(self.NEVER, self.NEVER),
            "check_rule_pack_counts":
                lambda: mod.check_rule_pack_counts({"pack_count": -1, "alert": -1}),
            "check_bilingual_badge": lambda: mod.check_bilingual_badge(-1),
        }

    # Checks with no expected value to replace. Healthy output for these IS
    # zero findings, so the sentinel method cannot tell dead from clean.
    NO_SENTINEL = {
        "check_bilingual_number_consistency": "compares ZH with EN, no SSOT",
        "check_doc_map_coverage": "set membership, not a count",
        "check_tool_map_coverage": "set membership, not a count",
        "check_image_tag_v_prefix": "flags a forbidden shape; none is healthy",
        "check_no_page_version": "flags a forbidden shape; none is healthy",
    }

    def test_every_check_main_calls_is_classified(self, monkeypatch):
        """A new check must say which kind it is, or this goes red."""
        called = _checks_called_by_main()
        classified = set(self._sentinel_calls(monkeypatch)) | set(self.NO_SENTINEL)
        assert called == classified, (
            f"unclassified: {sorted(called - classified)}; "
            f"no longer called by main(): {sorted(classified - called)}")

    def test_every_sentinel_check_reads_at_least_one_subject(self, monkeypatch):
        dead = [name for name, call in self._sentinel_calls(monkeypatch).items()
                if not call()]
        assert not dead, (
            f"these checks read nothing on the shipped tree, so they cannot "
            f"fail: {dead}. Point them at what they should read, or retire "
            f"them (and their patterns) instead of leaving them silent.")


# ============================================================
# #3981: `--fix` computes every repair first, then writes through the
# artifact entry
# ============================================================

_COUNTS = {"pack_count": 16, "alert": 161}
_TWO_BADGES = "bilingual-1%20pairs and rule%20packs-99- badges\n"


def test_two_names_of_one_file_keep_every_repair(tmp_path, monkeypatch):
    """`docs/README-root.md` is a symlink to `README.md` in this repo, so
    one file is reported under two names. The writes wait until every repair
    is computed, so each name must repair the same text: keyed by path, each
    name would hold its own copy and the last write would drop the repair
    made through the other, while both were reported fixed."""
    from _platform_fs import symlink_or_skip
    real = tmp_path / "README.md"
    _write(real, _TWO_BADGES)
    (tmp_path / "docs").mkdir()
    symlink_or_skip("../README.md", tmp_path / "docs" / "README-root.md")
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    got = mod._auto_fix(
        [mod.Issue("rule-pack-count", "error", "docs/README-root.md", 1, "x"),
         mod.Issue("bilingual-count", "error", "README.md", 1, "y")],
        96, _COUNTS)
    text = real.read_text(encoding="utf-8")
    assert len(got) == 2, [i.check for i in got]
    assert "rule%20packs-16-" in text and "bilingual-96%20pairs" in text, text
    assert (tmp_path / "docs" / "README-root.md").is_symlink()


_STDOUT_DRIVER = '''\
import sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import importlib.util
spec = importlib.util.spec_from_file_location("vdv", sys.argv[3])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
from _lib_output import exit_on_output_write_error
mod.REPO_ROOT = Path(sys.argv[4])
exit_on_output_write_error(lambda: mod._auto_fix(
    [mod.Issue("bilingual-count", "error", "a.md", 1, "x"),
     mod.Issue("bilingual-count", "error", "b.md", 1, "y")],
    96, {"pack_count": 16, "alert": 161}))()
'''


def test_no_file_is_written_when_a_later_target_is_this_process_stdout(tmp_path):
    """stdout appended onto the second target: rc 2, one line naming it,
    and the first target untouched. The bare writes repaired the first,
    then wrote the second while the shell appended the report to it (rc 0).
    Not quiet: a `🔧 Fixed` line printed before the writes succeed would
    land in b.md too."""
    a, b = tmp_path / "a.md", tmp_path / "b.md"
    _write(a, "bilingual-1%20pairs\n")
    _write(b, "bilingual-1%20pairs\n")
    tools = Path(mod.__file__).resolve().parent
    with open(b, "a", encoding="utf-8") as out:
        proc = subprocess.run(
            [sys.executable, "-c", _STDOUT_DRIVER, str(tools), str(tools.parent),
             mod.__file__, str(tmp_path)],
            stdout=out, stderr=subprocess.PIPE, text=True, encoding="utf-8",
            timeout=60)
    assert proc.returncode == 2, proc.stderr
    assert proc.stderr.strip().splitlines() == [
        f"ERROR: cannot write {b}: is this process's standard stream"
        " — internal output path, this is a bug or an unwritable workspace"], proc.stderr
    assert a.read_text(encoding="utf-8") == "bilingual-1%20pairs\n"
    assert b.read_text(encoding="utf-8") == "bilingual-1%20pairs\n"


def test_a_target_the_artifact_entry_refuses_is_rc2_one_line(
        tmp_path, monkeypatch, capsys):
    """Through the real `main()`: a reported file that is not a regular file
    (here a directory) is refused before anything is read or written — rc 2,
    one line, where a bare read ended in the crash handler
    (`unexpected internal error (IsADirectoryError)`)."""
    target = tmp_path / "README.md"
    target.mkdir()
    # An absolute `file`: `REPO_ROOT / file` is then the file itself, and the
    # other checks still read the real tree (they resolve against REPO_ROOT).
    monkeypatch.setattr(mod, "check_exporter_version", lambda *a, **k: [
        mod.Issue("bilingual-count", "error", str(target), 1, "x")])
    monkeypatch.setattr(sys, "argv", ["validate_docs_versions", "--fix"])
    with pytest.raises(SystemExit) as exc:
        mod.main()
    err = capsys.readouterr().err
    assert exc.value.code == 2, err
    assert err.strip().splitlines() == [
        f"ERROR: cannot write {target}: not a regular file"
        " — internal output path, this is a bug or an unwritable workspace"], err


def test_a_file_whose_repair_changes_nothing_is_not_rewritten(tmp_path, monkeypatch):
    """A badge already right counts as repaired but its file is left as it
    is: same inode, so no replace happened (a replace would also reset the
    mode, and fail on a file the user may not write)."""
    f = tmp_path / "README.md"
    _write(f, "rule%20packs-16- badge\n")
    before = f.stat().st_ino
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    issue = mod.Issue("rule-pack-count", "error", "README.md", 1, "x")
    assert mod._auto_fix([issue], 96, _COUNTS) == [issue]
    assert f.stat().st_ino == before


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
@pytest.mark.parametrize("before,after", [(0o640, 0o644), (0o755, 0o755)])
def test_a_repaired_file_gets_the_mode_a_checkout_would_give(
        before, after, tmp_path, monkeypatch):
    """Through `write_repo_artifact`: 0644, or 0755 for an executable file —
    the forced chmod made every repaired file 0644."""
    f = tmp_path / "README.md"
    _write(f, "bilingual-1%20pairs\n")
    f.chmod(before)
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    mod._auto_fix([mod.Issue("bilingual-count", "error", "README.md", 1, "x")],
                  96, _COUNTS)
    assert f.read_text(encoding="utf-8") == "bilingual-96%20pairs\n"
    assert f.stat().st_mode & 0o777 == after


def test_an_issue_the_repair_cannot_handle_is_not_read(tmp_path, monkeypatch):
    """Only the three repairable checks open a file: an unrepairable issue
    on a path that would block the read (a FIFO) is passed over."""
    import signal
    if not hasattr(os, "mkfifo") or not hasattr(signal, "SIGALRM"):
        pytest.skip("no FIFO / SIGALRM on this platform")
    os.mkfifo(tmp_path / "pipe.md")
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)

    def hung(signum, frame):
        raise AssertionError("opened a file no repair needed")
    prev = signal.signal(signal.SIGALRM, hung)
    signal.alarm(20)
    try:
        got = mod._auto_fix(
            [mod.Issue("exporter-version", "error", "pipe.md", 0, "x")],
            96, _COUNTS)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev)
    assert got == []


@pytest.mark.parametrize("name", sorted(mod.DOC_MAP_SKIP_NAMES))
def test_each_doc_map_skip_name_skips_a_tracked_file_the_dirs_do_not(name):
    """#4941: a name every tracked copy of which already sits under
    DOC_MAP_SKIP_DIRS (or that names no tracked file) skips nothing and only
    reads as if it did."""
    out = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files", "-z", "docs"],
                         capture_output=True, text=True, encoding="utf-8", check=True,
                         timeout=60).stdout
    live = [rel for rel in out.split("\0")
            if rel and rel.rsplit("/", 1)[-1] == name
            and not any(d in Path(rel).parts for d in mod.DOC_MAP_SKIP_DIRS)]
    assert live, f"{name}: no tracked docs/ file outside DOC_MAP_SKIP_DIRS has this name"
