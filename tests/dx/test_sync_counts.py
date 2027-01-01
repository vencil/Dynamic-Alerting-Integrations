#!/usr/bin/env python3
"""test_sync_counts.py — sync_counts.py：文件裡的計數由來源算出並寫回。"""

import ast
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from _pysource import parse_py

import _lib_makefile
import sync_counts
from _lib_output import OutputWriteError

SCRIPT = Path(sync_counts.__file__).resolve()

# ⛔ #1540: the expected rule set is a literal HERE, not read back from
# `sync_counts.COUNT_RULE_IDS`. The module compares what it built with its own
# constant, so an edit that removes a rule from both satisfies it; the number
# in that document would then go stale with every gate green. This third copy
# is what puts retiring a published number in front of a reviewer.
PINNED_COUNT_RULE_IDS = (
    "precommit-hook-breakdown",
    "dev-rules-jsx-tools",
    "readme-rule-pack-badge",
    "readme-coverage-badge",
    "readme-en-coverage-badge",
    "cli-reference-supported-tenants",
    "cli-reference-en-supported-tenants",
    "decision-makers-maturity",
    "decision-makers-en-maturity",
)


def _rule(file="doc.md", pattern=r"\d+ things", replacement="3 things", **over):
    return {"id": file, "file": file, "desc": f"probe {file}", "pattern": pattern,
            "replacement": replacement, "source": "src.yaml", "source_ok": True, **over}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """An empty repo root; `repo(rules, **files)` sets the rules and files."""
    monkeypatch.setattr(sync_counts, "REPO_ROOT", tmp_path)

    def setup(*rules):
        monkeypatch.setattr(sync_counts, "_build_count_rules", lambda: list(rules))
        return tmp_path
    return setup


# ── the counts ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("indent", ["", "  "], ids=["top-level", "nested"])
def test_jsx_tools_are_counted_in_both_registry_shapes(indent, tmp_path, monkeypatch):
    registry = tmp_path / "docs" / "assets" / "tool-registry.yaml"
    registry.parent.mkdir(parents=True)
    registry.write_text(f"tools:\n{indent}- key: alpha\n{indent}  title: A\n{indent}- key: beta\n",
                        encoding="utf-8")
    monkeypatch.setattr(sync_counts, "REPO_ROOT", tmp_path)
    assert sync_counts._count_jsx_tools() == 2


def test_hook_stages_are_classified(tmp_path, monkeypatch):
    monkeypatch.setattr(sync_counts, "REPO_ROOT", tmp_path)
    assert sync_counts._count_precommit_hook_stages() == (0, 0, 0)
    (tmp_path / ".pre-commit-config.yaml").write_text(
        "default_stages: [pre-commit]\n"
        "repos:\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: a-default\n"
        "      - id: b-explicit\n"
        "        stages: [pre-commit]\n"
        "      - id: c-manual\n"
        "        stages: [manual]\n"
        "      - id: d-push\n"
        "        stages: [pre-push]\n"
        "      - id: e-manual\n"
        "        stages: [manual]\n", encoding="utf-8")
    assert sync_counts._count_precommit_hook_stages() == (2, 2, 1)


class TestRulePackCountSharedWithChecker:
    """#1451: the badge's writer and its checker count with one function."""

    @staticmethod
    def _tree(tmp_path, monkeypatch, names):
        """Per name a source pack and its ConfigMap copy (a ConfigMap alone
        is not a pack, #4989)."""
        k8s = tmp_path / "k8s" / "03-monitoring"
        k8s.mkdir(parents=True)
        packs = tmp_path / "rule-packs"
        packs.mkdir()
        for name in names:
            (packs / f"rule-pack-{name}.yaml").write_text("groups: []\n", encoding="utf-8")
            (k8s / f"configmap-rules-{name}.yaml").write_text(
                f"kind: ConfigMap\nmetadata: {{name: prometheus-rules-{name}}}\ndata: {{}}\n",
                encoding="utf-8")
        monkeypatch.setattr(sync_counts, "REPO_ROOT", tmp_path)
        # The module the WRITER holds, not sys.modules: another test file loads
        # validate_docs_versions afresh, and patching that copy is a no-op.
        monkeypatch.setitem(sync_counts.count_rule_packs.__globals__, "RULE_PACKS_DIR", packs)

    @pytest.mark.parametrize("names,want", [
        (["platform", "redis"], 2),
        (["custom-alerts", "redis"], 1),  # the tenants' own alerts are not a platform pack
    ])
    def test_writer_counts_what_the_checker_counts(self, names, want, tmp_path, monkeypatch):
        self._tree(tmp_path, monkeypatch, names)
        assert sync_counts.count_rule_packs()["pack_count"] == want
        assert sync_counts._count_rule_packs() == want

    def test_no_rule_pack_is_no_source(self, tmp_path, monkeypatch):
        self._tree(tmp_path, monkeypatch, [])
        rules = {r["id"]: r for r in sync_counts._build_count_rules()}
        assert rules["readme-rule-pack-badge"]["source_ok"] is False


# ── the rule set against the real repo ──────────────────────────────────────

def test_the_rule_set_is_pinned():
    ids = tuple(r["id"] for r in sync_counts._build_count_rules())
    assert ids == PINNED_COUNT_RULE_IDS == sync_counts.COUNT_RULE_IDS, (
        "少一條 = 那份文件的數字從此不再同步，而其他閘門都會是綠的。"
        "若這是刻意退役，請在同一顆 commit 說明哪個數字不再被維護。")


def test_a_rule_survives_an_unreadable_source(tmp_path, monkeypatch):
    """Nothing to count anywhere: every rule is still there, without a source."""
    monkeypatch.setattr(sync_counts, "REPO_ROOT", tmp_path)
    rules = {r["id"]: r for r in sync_counts._build_count_rules()}
    assert tuple(rules) == PINNED_COUNT_RULE_IDS
    assert rules["dev-rules-jsx-tools"]["source_ok"] is False


def test_the_maturity_list_is_readmes_with_its_links_moved(tmp_path, monkeypatch):
    monkeypatch.setattr(sync_counts, "REPO_ROOT", tmp_path)
    (tmp_path / "README.md").write_text(
        "## 成熟度\n\n- **甲**：x（[說明](docs/a.md)）。\n- **乙**：y。\n\n別的\n", encoding="utf-8")
    assert sync_counts._maturity("README.md", "## 成熟度") == (
        "- **甲**：x（[說明](../a.md)）。\n- **乙**：y。\n")
    assert sync_counts._maturity("README.md", "## 沒有這節") == ""
    (tmp_path / "README.md").write_bytes(b"\xff\xfe")
    with pytest.raises(OutputWriteError):
        sync_counts._maturity("README.md", "## 成熟度")


def test_the_repo_is_in_sync_today():
    r = subprocess.run([sys.executable, str(SCRIPT), "--check"], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=300)
    assert r.returncode == 0, r.stdout[-1200:] + r.stderr[-600:]
    assert r.stdout.count("already up to date") == len(PINNED_COUNT_RULE_IDS), r.stdout


def test_the_hook_sentence_with_the_old_third_term_is_still_rewritten():
    rule = next(r for r in sync_counts._build_count_rules()
                if r["id"] == "precommit-hook-breakdown")
    old = "39 auto-run + 14 manual-stage + 3 pre-push hooks"
    assert re.sub(rule["pattern"], rule["replacement"], old) == rule["replacement"]


def test_make_version_check_runs_the_check():
    recipe = _lib_makefile.text(sync_counts.REPO_ROOT).split("\nversion-check:", 1)[1]
    assert "sync_counts.py --check" in recipe.split("\n.PHONY", 1)[0]


# ── what a run does ─────────────────────────────────────────────────────────

def test_each_broken_rule_gets_its_own_diagnosis(repo):
    """Three repairs (the source, the file path, the pattern), three labels."""
    root = repo(_rule(source_ok=False), _rule("gone.md"), _rule())
    (root / "doc.md").write_text("nothing countable\n", encoding="utf-8")
    changes = sync_counts.apply_count_updates(write=False)
    assert [c[0] for c in changes] == ["NO-SOURCE", "MISSING", "DEAD"]
    assert "src.yaml" in changes[0][2] and "Restore the source" in changes[0][2]
    assert "gone.md" in changes[1][2]


@pytest.mark.parametrize("argv", [["--check"], ["--dry-run"], []], ids=lambda a: a[0] if a else "write")
@pytest.mark.parametrize("broken", [{"source_ok": False}, {"file": "gone.md"}, {"pattern": "absent"}],
                         ids=["no-source", "missing", "dead"])
def test_a_broken_rule_fails_every_mode(argv, broken, repo, capsys):
    root = repo(_rule(**broken))
    (root / "doc.md").write_text("3 things\n", encoding="utf-8")
    assert sync_counts.main(argv) == 1
    out = capsys.readouterr().out
    assert "❌ 1 count rule(s)" in out and "✅" not in out


@pytest.mark.parametrize("argv,rc,after", [
    (["--check"], 1, "9 things\n"),
    (["--dry-run"], 0, "9 things\n"),
    ([], 0, "3 things\n"),
], ids=["check", "dry-run", "write"])
def test_a_stale_count_per_mode(argv, rc, after, repo, capsys):
    doc = repo(_rule()) / "doc.md"
    doc.write_text("9 things\n", encoding="utf-8")
    assert sync_counts.main(argv) == rc
    assert "9 things → 3 things" in capsys.readouterr().out
    assert doc.read_text(encoding="utf-8") == after


def test_one_stale_occurrence_beside_a_current_one_is_an_update(repo):
    doc = repo(_rule()) / "doc.md"
    doc.write_text("3 things, 9 things\n", encoding="utf-8")
    assert sync_counts.apply_count_updates()[0][0] == "UPDATE"
    assert doc.read_text(encoding="utf-8") == "3 things, 3 things\n"


def test_two_rules_on_one_file_both_land_and_a_refused_target_writes_nothing(repo):
    rules = [_rule("README.md", r"packs-\d+", "packs-16"),
             _rule("README.md", r"\d+ tools", "224 tools")]
    root = repo(*rules)
    readme = root / "README.md"
    readme.write_text("packs-15 and 223 tools\n", encoding="utf-8")
    sync_counts.apply_count_updates()
    assert readme.read_text(encoding="utf-8") == "packs-16 and 224 tools\n"

    readme.write_text("packs-15 and 223 tools\n", encoding="utf-8")
    (root / "dir.md").mkdir()
    repo(*rules, _rule("dir.md"))
    with pytest.raises(OutputWriteError):
        sync_counts.apply_count_updates()
    assert readme.read_text(encoding="utf-8") == "packs-15 and 223 tools\n"


def test_a_target_that_cannot_be_read_is_rc_2(repo, capsys):
    doc = repo(_rule()) / "doc.md"
    doc.write_bytes(b"\xff\xfe")
    with pytest.raises(SystemExit) as exc:
        sync_counts.main(["--check"])
    assert exc.value.code == 2
    assert f"cannot read {doc}: not UTF-8" in capsys.readouterr().err


def test_a_read_error_is_the_read_direction_error(tmp_path, monkeypatch):
    f = tmp_path / "a.md"
    f.write_text("x", encoding="utf-8")

    def denied(self, *a, **k):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(OutputWriteError) as exc:
        sync_counts._read_target(f)
    assert exc.value.action == "read" and exc.value.path == str(f)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFO on this platform")
def test_a_fifo_target_is_refused_not_waited_on(tmp_path):
    os.mkfifo(tmp_path / "pipe.md")
    with pytest.raises(OutputWriteError, match="not a regular file"):
        sync_counts._read_target(tmp_path / "pipe.md")


# ── no message hands out the cheaper repair (#1540) ─────────────────────────

def _printable_strings(path):
    """Every string literal outside a docstring."""
    tree = parse_py(path)
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.body and isinstance(n.body[0], ast.Expr)}
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


def test_no_message_names_the_rule_set_constant(tmp_path):
    """Deleting a rule with its constant entry turns every gate green, so no
    message may point someone racing to green at it."""
    assert [s for s in _printable_strings(SCRIPT) if "COUNT_RULE_IDS" in s] == []
    probe = tmp_path / "probe.py"
    probe.write_text('"""COUNT_RULE_IDS"""\ndef f():\n    """COUNT_RULE_IDS"""\n'
                     '    print("drop its COUNT_RULE_IDS entry")\n', encoding="utf-8")
    assert _printable_strings(probe) == ["drop its COUNT_RULE_IDS entry"]
