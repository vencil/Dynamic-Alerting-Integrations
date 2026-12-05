"""Contract tests for the shared PR-body bypass parser (#4442).

``_lint_helpers.parse_bypass_tag`` is the one gate every class (b) lint's
``bypass-lint:`` escape goes through, so its looseness was every lint's
looseness. #4435's blind review called it directly and got a reason back for
four bodies no reviewer would read as a bypass (the table in #4442):

  - the block inside an HTML comment — invisible on the PR page, so "the
    bypass stays in the PR description for the reviewer" did not hold;
  - an empty ``reason:`` followed by a blank line and the next section;
  - the block quoted in a code fence, with the tools' own
    ``<why ...>`` template as its reason;
  - the tag in the middle of a word (``xbypass-lint:``).

Each one has a case below. The second half pins the documented list of
registered lint-names (lint-policy §4) to what the code actually passes to
``parse_bypass_tag`` — derived from the call sites, not transcribed.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools" / "lint"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

from _lint_helpers import parse_bypass_tag, visible_pr_body  # noqa: E402
from _tree import repo_files  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bypass_shapes import issue_table  # noqa: E402

GOOD = "bypass-lint: x\nreason: the fixture value is a documented test sentinel\n"


# ---------------------------------------------------------------------------
# The four shapes from #4442 — each must NOT bypass
# ---------------------------------------------------------------------------
ISSUE_TABLE = issue_table("x")


@pytest.mark.parametrize("shape", sorted(ISSUE_TABLE))
def test_the_issue_table_shapes_do_not_bypass(shape):
    assert parse_bypass_tag(ISSUE_TABLE[shape], "x") is None


@pytest.mark.parametrize("body", [
    # the same live block, after each hidden/quoted one: the hidden one must
    # not swallow it and the live one must still be found
    ISSUE_TABLE["html-comment"] + "\n" + GOOD,
    ISSUE_TABLE["code-fence-template"] + "\n" + GOOD,
    GOOD.replace("\n", "\r\n"),           # GitHub's web editor sends CRLF
    "Summary\n\n  " + GOOD,                # copied with the tools' indent
    GOOD + "issue: #123\n",
    "> ```\n> quoted\n> ```\n\n" + GOOD,   # a closed fence in a quote ends there
], ids=["after-comment", "after-fence", "crlf", "indented", "with-issue", "after-quoted-fence"])
def test_a_live_block_still_bypasses(body):
    assert parse_bypass_tag(body, "x") == "the fixture value is a documented test sentinel"


@pytest.mark.parametrize("body", [
    "<!-- bypass-lint: x\nreason: never closed, GitHub hides the rest\n",
    "~~~\nbypass-lint: x\nreason: tilde fence\n~~~\n",
    "````md\n```\n```\nbypass-lint: x\nreason: still inside the 4-tick fence\n````\n",
    "```\nunclosed fence runs to the end\nbypass-lint: x\nreason: quoted\n",
    "1. add this:\n    ```\n    bypass-lint: x\n    reason: example nested in a list\n    ```\n",
    "- ```\n  bypass-lint: x\n  reason: fence opened on the list marker\n  ```\n",
    "bypass-lint: x\nreason: <理由>\n",                       # template from #4444's body
    "bypass-lint: x\nreason: <>=30 words>\n",                  # check_helm_values_secrets
    "bypass-lint: x\nreason:   \n",
    "bypass-lint: x\n\nreason: a blank line separates it from the tag\n",
    "bypass-lint: x — one line form\n",
    "- bypass-lint: x\n  reason: a list item is not a tag line\n",
], ids=["unclosed-comment", "tilde-fence", "longer-fence", "unclosed-fence",
        "list-nested-fence", "fence-on-list-marker",
        "placeholder-zh", "placeholder-helm", "blank-reason", "gap-line",
        "one-line", "bullet"])
def test_more_non_bypasses(body):
    assert parse_bypass_tag(body, "x") is None


def test_a_reason_that_mentions_a_placeholder_is_still_a_reason():
    body = "bypass-lint: x\nreason: <changeme> is the chart's documented install-time placeholder\n"
    assert parse_bypass_tag(body, "x").startswith("<changeme> is")


def test_the_reason_is_its_own_line_not_the_rest_of_the_body():
    """Before #4442 the reason ran on to the next blank line, so an empty
    ``reason:`` swallowed the following section as its text."""
    assert parse_bypass_tag(GOOD + "## Test plan\n", "x") == (
        "the fixture value is a documented test sentinel")


def test_visible_body_keeps_prose_and_drops_hidden_parts():
    body = "a\r\n<!-- c -->b\n```\nq\n```\nd"
    assert visible_pr_body(body) == "a\nb\nd"


# ---------------------------------------------------------------------------
# Registered lint-names: lint-policy §4 vs the call sites
# ---------------------------------------------------------------------------
POLICY = REPO_ROOT / "docs" / "internal" / "lint-policy.md"
RATCHET_RULES = REPO_ROOT / "tools" / "portal" / "eslint-rules" / "ratchet-rules.json"
_LIST_HEAD = "**已註冊的 bypass lint-name**"
_STATIC_ITEM = re.compile(r"^- `(?P<name>[\w-]+)` — `(?P<file>[\w.]+\.py)`")
_ANY_FILE = re.compile(r"`(check_\w+\.py)`")


def _module_str_constants(tree: ast.Module) -> dict:
    out = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = node.value.value
    return out


def bypass_call_sites():
    """``(static {(name, file)}, {file with a computed name})`` from every
    ``parse_bypass_tag(body, <name>)`` call under scripts/."""
    static, dynamic = set(), set()
    for path in repo_files(".py"):
        rel = path.relative_to(REPO_ROOT).as_posix()
        if not rel.startswith("scripts/") or path.name == "_lint_helpers.py":
            continue
        text = path.read_text(encoding="utf-8")
        if "parse_bypass_tag" not in text:
            continue
        tree = ast.parse(text)
        consts = _module_str_constants(tree)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "parse_bypass_tag"):
                continue
            arg = node.args[1] if len(node.args) > 1 else None
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                static.add((arg.value, path.name))
            elif isinstance(arg, ast.Name) and arg.id in consts:
                static.add((consts[arg.id], path.name))
            else:
                dynamic.add(path.name)
    return static, dynamic


def documented_names():
    lines = POLICY.read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(_LIST_HEAD))
    static, dynamic = set(), set()
    for line in lines[start + 1:]:
        if not line.strip():
            if static or dynamic:
                break
            continue
        if not line.startswith("- "):
            break
        m = _STATIC_ITEM.match(line)
        if m:
            static.add((m["name"], m["file"]))
        else:
            dynamic.update(_ANY_FILE.findall(line))
    return static, dynamic


def test_call_site_scan_finds_the_known_callers():
    """Green for the right reason: the scan sees literal, constant-named and
    computed names (an empty scan would agree with an empty doc list)."""
    static, dynamic = bypass_call_sites()
    names = {n for n, _ in static}
    assert {"codename-leak", "helm-values-secrets", "env-bool-parsers"} <= names
    assert "check_eslint_suppressions.py" in dynamic


def test_policy_list_matches_the_call_sites():
    code_static, code_dynamic = bypass_call_sites()
    doc_static, doc_dynamic = documented_names()
    assert doc_static == code_static, (
        f"lint-policy §4 {_LIST_HEAD} is out of step with the code.\n"
        f"  in code, not documented: {sorted(code_static - doc_static)}\n"
        f"  documented, not in code: {sorted(doc_static - code_static)}")
    assert doc_dynamic == code_dynamic, (
        f"callers with a computed lint-name: code {sorted(code_dynamic)}, "
        f"documented {sorted(doc_dynamic)}")


def test_no_bypass_name_opens_two_gates():
    """The ratchet rules' names (the computed ones) and the literal names
    share one namespace: a collision would let one block pass two lints."""
    static, _ = bypass_call_sites()
    rules = json.loads(RATCHET_RULES.read_text(encoding="utf-8"))["rules"]
    ratchet = [r["bypass"] for r in rules.values()]
    all_names = [n for n, _ in static] + ratchet
    assert len(all_names) == len(set(all_names)), sorted(all_names)


# ---------------------------------------------------------------------------
# Callers with no bypass test of their own: drive each main() once with a
# live block (green) and with every issue-table shape (still red), so the
# wiring is measured here rather than assumed from "it calls the helper".
# ---------------------------------------------------------------------------
import check_ad_hoc_git_scripts as _adhoc  # noqa: E402
import check_bat_ascii_purity as _bat  # noqa: E402
import check_helm_values_secrets as _helm  # noqa: E402


def _drive_adhoc(monkeypatch, tmp_path):
    monkeypatch.setattr(_adhoc, "find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(_adhoc, "scan_full", lambda repo: [Path("tools/_commit.ps1")])
    monkeypatch.setattr(sys, "argv", ["prog", "--full-scan"])
    return _adhoc.main()


def _drive_bat(monkeypatch, tmp_path):
    bat = tmp_path / "scripts" / "ops" / "x.bat"
    bat.parent.mkdir(parents=True)
    bat.write_bytes("@echo off\r\nREM — em dash\r\n".encode("utf-8"))
    monkeypatch.setattr(_bat, "find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["prog", str(bat)])
    return _bat.main()


def _drive_helm(monkeypatch, tmp_path):
    monkeypatch.setattr(_helm, "find_scope_files", lambda: [_helm.REPO_ROOT / "helm" / "x.yaml"])
    monkeypatch.setattr(_helm, "scan_file_full", lambda fp: [(3, "password", "hunter2")])
    monkeypatch.setattr(sys, "argv", ["prog", "--ci", "--full-scan"])
    return _helm.main()


_UNTESTED_CALLERS = {
    "ad-hoc-git-scripts": _drive_adhoc,
    "bat-ascii-purity": _drive_bat,
    "helm-values-secrets": _drive_helm,
}


@pytest.mark.parametrize("name", sorted(_UNTESTED_CALLERS))
def test_untested_callers_bypass_only_on_a_live_block(monkeypatch, tmp_path, name):
    drive = _UNTESTED_CALLERS[name]
    monkeypatch.delenv("PR_BODY", raising=False)
    assert drive(monkeypatch, tmp_path / "none") == 1
    for shape, body in issue_table(name).items():
        monkeypatch.setenv("PR_BODY", body)
        assert drive(monkeypatch, tmp_path / shape) == 1, shape
    monkeypatch.setenv("PR_BODY", GOOD.replace("bypass-lint: x", f"bypass-lint: {name}"))
    assert drive(monkeypatch, tmp_path / "live") == 0
