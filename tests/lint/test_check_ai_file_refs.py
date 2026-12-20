"""Tests for scripts/tools/lint/check_ai_file_refs.py (#5041).

Product docs may not reference agent files; agent files may point at product
docs. Pinned here:
  - each agent-file spelling is caught, look-alikes are not
  - the root READMEs may name AGENTS.md (the cross-vendor entry) but nothing else
  - a doc whose front-matter audience names ai-agent / ai-agents is exempt
  - docs/internal/ and changelogs are out of scope; a symlink to a root README
    is judged as that README
  - the real repository is clean
  - the scan covers every path the pre-commit hook fires on
  - product code (Go under components/, Python under scripts/tools/) may not
    cite an agent-file rule (`AGENTS.md NN-...`, `CLAUDE.md §...`,
    `agent-rulebook`); a plain mention telling history is not caught (#5060)
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
import yaml
from _platform_fs import symlink_or_skip

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_ai_file_refs.py"

_spec = importlib.util.spec_from_file_location("check_ai_file_refs", _SCRIPT)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


@pytest.mark.parametrize("line", [
    "see CLAUDE.md for the routing table",
    "[guide](../../AGENTS.md)",
    "GEMINI.md is read by Gemini CLI",
    "skills live in .agents/skills/",
    "the hook is in `.claude/settings.json`",
    "Cursor reads .cursor/skills/",
    "Copilot reads .github/instructions/x.md",
    "tools/portal/CLAUDE.md lists the lints",
    "[rules](internal/agents/agent-rulebook.md)",
    "see docs/internal/agents/review-bots.md",
    "see docs/internal/agents",
    "[rules](../internal/agents/agent-rulebook.md)",
    "[rules](./internal/agents/agent-rulebook.md)",
    "[rules](../../internal/agents/agent-rulebook.md)",
])
def test_agent_file_references_are_caught(line):
    assert mod.violations_in("docs/x.md", line + "\n")


@pytest.mark.parametrize("line", [
    "MY-AGENTS.md is unrelated",
    "foo.claude/bar is not the directory",
    "Claude Code is a product name, not a file",
    "the agents/ directory of some other tool",
    "external/agents/ is another tool's folder",
    "internal/agents-rules is a different path",
    "myinternal/agents/ is not the folder",
    "the Go package components/tenant-api/internal/agents/",
    "see https://example.org/docs/internal/agents/README.md",
])
def test_look_alikes_are_not_caught(line):
    assert mod.violations_in("docs/x.md", line + "\n") == []


def test_root_readme_may_name_agents_md_only():
    assert mod.violations_in("README.md", "| [`AGENTS.md`](AGENTS.md) |\n") == []
    assert mod.violations_in("README.en.md", "see AGENTS.md\n") == []
    assert mod.violations_in("README.md", "see CLAUDE.md\n")
    assert mod.violations_in("docs/x.md", "see AGENTS.md\n")


@pytest.mark.parametrize("audience", ["[ai-agent]", "[contributors, ai-agents]",
                                      "['maintainers', 'ai-agent']",
                                      "[ai-agent]  # agent docs", "ai-agent"])
def test_docs_written_for_agents_are_exempt(audience):
    text = f"---\ntitle: x\naudience: {audience}\n---\nsee CLAUDE.md\n"
    assert mod.violations_in("docs/adr/x.md", text) == []


@pytest.mark.parametrize("block", [
    "  - ai-agent\n",
    "- maintainers\n- 'ai-agents'  # x\n",
    "  - maintainers\n  # agent readers\n\n  - ai-agent\n",
])
def test_a_block_sequence_audience_is_exempt_too(block):
    """YAML layout must not decide the exemption."""
    text = f"---\naudience:\n{block}title: x\n---\nsee CLAUDE.md\n"
    assert mod.violations_in("docs/x.md", text) == []


def test_a_block_sequence_without_agents_is_not_exempt():
    text = "---\naudience:\n  - platform-engineers\n---\nsee CLAUDE.md\n"
    assert mod.violations_in("docs/x.md", text)


def test_other_audiences_are_not_exempt():
    text = "---\naudience: [platform-engineers]\n---\nsee CLAUDE.md\n"
    assert mod.violations_in("docs/x.md", text)
    # an audience line in the body is not front matter
    assert mod.violations_in("docs/x.md", "audience: [ai-agent]\nsee CLAUDE.md\n")


def test_scope(tmp_path):
    def w(rel, text):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    w("docs/public.md", "see CLAUDE.md\n")
    w("docs/internal/agent-notes.md", "see CLAUDE.md\n")
    w("docs/CHANGELOG.md", "moved to AGENTS.md\n")
    w("rule-packs/README.md", "see .agents/\n")
    w("components/x/README.md", "see .claude/\n")
    w("README.md", "| [`AGENTS.md`](AGENTS.md) |\n")
    symlink_or_skip("../README.md", tmp_path / "docs" / "README-root.md")
    found = {f for f, _, _ in mod.scan(tmp_path)}
    assert found == {"docs/public.md", "rule-packs/README.md",
                     "components/x/README.md"}


def test_a_link_out_of_the_checkout_is_never_opened(tmp_path):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    outside = tmp_path / "outside.md"
    outside.write_text("see CLAUDE.md\n", encoding="utf-8")
    symlink_or_skip(outside, root / "docs" / "leak.md")
    assert mod.scan(root) == []


def test_the_repository_is_clean():
    assert mod.scan(REPO_ROOT) == []


def test_the_scan_covers_every_path_the_hook_fires_on():
    """A file that fires the hook but is not scanned would pass in silence."""
    config = yaml.safe_load(
        (REPO_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hooks = [h for repo in config["repos"] for h in repo["hooks"]
             if h["id"] == "ai-file-refs-check"]
    assert len(hooks) == 1
    files_re = re.compile(hooks[0]["files"])
    for rel in ("docs/getting-started/x.md", "docs/adr/README.md",
                "rule-packs/README.md", "components/da-tools/README.md",
                "README.md", "README.en.md",
                "components/threshold-exporter/app/x_test.go",
                "components/tenant-api/internal/gitops/x.go",
                "scripts/tools/ops/x.py", "scripts/tools/lint/check_ai_file_refs.py"):
        assert files_re.search(rel), rel
        assert any(Path(rel).match(g) or
                   (g.startswith(("docs/**", "components/**", "scripts/tools/**"))
                    and rel.startswith(g.split("**")[0])
                    and rel.endswith(g.rsplit("*", 1)[1]))
                   for g in mod.SCAN_GLOBS + mod.CODE_SCAN_GLOBS), rel
    # The other direction: a file a code glob scans must fire the hook, or a
    # new citation lands without the hook ever running on it.
    for g in mod.CODE_SCAN_GLOBS:
        sample = g.replace("**", "a/b").replace("*", "x")
        assert files_re.search(sample), (g, sample)


@pytest.mark.parametrize("line", [
    "// Tenant ids are fixture names (AGENTS.md NN-tenant-agnostic).",
    "// global default (test-seam discipline, CLAUDE.md §測試注入 Seam).",
    "// see CLAUDE.md, §Skill 體系",
    "# per GEMINI.md NN-lang",
    "    silently replaced by the default (agent-rulebook D-06).",
    "    see docs/internal/agents/agent-rulebook-shapes.md",
    "# scan. AGENTS.md non-negotiable NN-tenant-agnostic names the scope",
    "// per AGENTS.md's NN-lang",
    "// see AGENTS.md#nn-tenant-agnostic",
    "// AGENTS.md 的 NN-lang",
    "// AGENTS.md 的 #nn-lang",
])
def test_rule_citations_in_code_are_caught(line):
    assert mod.code_violations_in(f"package x\n{line}\n") == [(2, line.strip())]


@pytest.mark.parametrize("line", [
    "# CLAUDE.md used to carry the version sentence; it moved to mkdocs.yml",
    "// Tenant ids are fixture names (docs/internal/dev-rules.md §2).",
    "// docs/internal/test-map.md §測試注入 Seam",
    "MY-AGENTS.md NN-x",
    "my-agent-rulebook",
    "CLAUDE.md used to live in §3 of README",
    "AGENTS.md lists the NNN-kebab-case ADR names",
])
def test_plain_mentions_in_code_are_not_caught(line):
    assert mod.code_violations_in(f"{line}\n") == []


def test_code_scope(tmp_path):
    def w(rel, text):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    cite = "// fixture names (AGENTS.md NN-tenant-agnostic)\n"
    w("components/x/app/a_test.go", cite)
    w("scripts/tools/ops/b.py", "# agent-rulebook D-06\n")
    w("scripts/tools/lint/check_ai_file_refs.py", "# agent-rulebook\n")
    w("tests/c.py", "# agent-rulebook D-06\n")
    w("components/x/app/d.yaml", cite)
    found = {f for f, _, _ in mod.scan(tmp_path)}
    assert found == {"components/x/app/a_test.go", "scripts/tools/ops/b.py"}
