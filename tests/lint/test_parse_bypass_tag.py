"""Contract tests for the shared PR-body bypass parser (#4442).

``_lint_helpers.parse_bypass_tag`` is the one gate every class (b) lint's
``bypass-lint:`` escape goes through, so its looseness was every lint's
looseness. #4435's blind review called it directly and got a reason back for
four bodies no reviewer would read as a bypass (the table in #4442): the block
inside an HTML comment, an empty ``reason:`` followed by the next section,
the block quoted in a code fence, the tag in the middle of a word.

A regex that stripped comments and fences fixed those four and the next blind
review found more of the same kind on both sides (a fence "closed" by a line
CommonMark keeps as content, an indented code block, multi-line HTML
attributes, a link reference definition; and real blocks hidden after a
literal ``<!--``). Visibility is now decided by a CommonMark parser: the block
must sit in a top-level paragraph. Every shape either review measured is a
row in REJECT or ACCEPT below.

The second half pins the documented list of registered lint-names
(lint-policy §4) to what the code passes to ``parse_bypass_tag``, and the
pre-commit hooks of those lints to the parser's dependency.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools" / "lint"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import _lint_helpers  # noqa: E402
from _lint_helpers import parse_bypass_tag, top_level_paragraph_lines  # noqa: E402
from _tree import repo_files  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bypass_shapes import issue_table  # noqa: E402

REASON = "the fixture value is a documented test sentinel"
GOOD = f"bypass-lint: x\nreason: {REASON}\n"
LIVE_REASON = "inside fence on GitHub"   # the blind review's A1-A3 reason


# ---------------------------------------------------------------------------
# Must NOT bypass
# ---------------------------------------------------------------------------
REJECT = {
    **{f"issue-{k}": v for k, v in issue_table("x").items()},
    # round-2 blind review, blocking: lines CommonMark keeps INSIDE the fence
    "A1-indented-closer": f"```\n        ```\nbypass-lint: x\nreason: {LIVE_REASON}\n```\n",
    "A2-list-marker-closer": f"```\n- ```\nbypass-lint: x\nreason: {LIVE_REASON}\n```\n",
    "A3-tab-closer": f"```\n\t```\nbypass-lint: x\nreason: {LIVE_REASON}\n```\n",
    # round-2 blind review, non-blocking false accepts
    "indented-code-block": "Summary\n\n    bypass-lint: x\n    reason: an indented code block\n",
    "html-attribute": '<a title="\nbypass-lint: x\nreason: inside an attribute">t</a>\n',
    "img-alt": 'see <img alt="\nbypass-lint: x\nreason: alt text is not prose" src="a.png">\n',
    "link-reference-definition": "[//]: # (\nbypass-lint: x\nreason: a link reference definition\n)\n",
    "script-block": "<script>\nbypass-lint: x\nreason: inside a script block\n</script>\n",
    # round-1 shapes
    "unclosed-comment": "<!-- bypass-lint: x\nreason: never closed, GitHub hides the rest\n",
    "tilde-fence": "~~~\nbypass-lint: x\nreason: tilde fence\n~~~\n",
    "longer-fence": "````md\n```\n```\nbypass-lint: x\nreason: still inside the 4-tick fence\n````\n",
    "unclosed-fence": "```\nunclosed fence runs to the end\nbypass-lint: x\nreason: quoted\n",
    "list-nested-fence": "1. add this:\n    ```\n    bypass-lint: x\n    reason: example nested in a list\n    ```\n",
    "blank-reason": "bypass-lint: x\nreason:   \n",
    "gap-line": "bypass-lint: x\n\nreason: a blank line separates it from the tag\n",
    "one-line": "bypass-lint: x — one line form\n",
    "reason-not-at-line-start": "bypass-lint: x\nthe reason: this line does not start with reason:\n",
    # only TOP-LEVEL paragraphs count (lint-policy §4)
    "list-item": "- bypass-lint: x\n  reason: a list item is not a top-level paragraph\n",
    "blockquote": "> bypass-lint: x\n> reason: a quote is someone else's text\n",
    "table-cell": "| bypass-lint: x |\n| --- |\n| reason: in a table |\n",
    "strikethrough": "~~bypass-lint: x\nreason: struck out, reads as withdrawn~~\n",
    "setext-heading": "bypass-lint: x\nreason: the next line makes this a heading\n---\n",
    # placeholders (N3)
    "placeholder-zh": "bypass-lint: x\nreason: <理由>\n",
    "placeholder-helm": "bypass-lint: x\nreason: <>=30 words>\n",
    "placeholder-trailing-dot": "bypass-lint: x\nreason: <why>.\n",
    "placeholder-in-code": "bypass-lint: x\nreason: `<why this is legitimate>`\n",
    "placeholder-escaped-entity": "bypass-lint: x\nreason: &lt;why&gt;\n",
}

# ---------------------------------------------------------------------------
# MUST bypass, with exactly REASON
# ---------------------------------------------------------------------------
ACCEPT = {
    "plain": GOOD,
    "crlf": GOOD.replace("\n", "\r\n"),                   # the web editor sends CRLF
    "indented-2": "Summary\n\n  " + GOOD,
    "with-issue": GOOD + "issue: #123\n",
    "same-paragraph-as-prose": "Summary line\n" + GOOD,
    "bold-tag": f"**bypass-lint: x**\nreason: {REASON}\n",
    "after-comment": issue_table("x")["html-comment"] + "\n" + GOOD,
    "after-fence": issue_table("x")["code-fence-template"] + "\n" + GOOD,
    "after-quoted-fence": "> ```\n> quoted\n> ```\n\n" + GOOD,
    # round-2 blind review, false rejections
    "after-fenced-unclosed-comment": "```html\n<!-- example\n```\n\n" + GOOD,
    "after-inline-code-comment-opener": "Write `<!--` to hide text.\n\n" + GOOD,
    "after-empty-comment": "<!-->\n\n" + GOOD,
    "after-code-block-with-backticks": "    ```\n    not a fence\n\n" + GOOD,
    # collapsed, but one click shows it: a paragraph between blank lines
    "inside-details": "<details><summary>bypass</summary>\n\n" + GOOD + "\n</details>\n",
}


@pytest.mark.parametrize("case", sorted(REJECT))
def test_shapes_that_must_not_bypass(case):
    assert parse_bypass_tag(REJECT[case], "x") is None


@pytest.mark.parametrize("case", sorted(ACCEPT))
def test_shapes_that_must_bypass(case):
    assert parse_bypass_tag(ACCEPT[case], "x") == REASON


@pytest.mark.parametrize("written, shown", [
    ("`<changeme>` is the chart's documented install-time placeholder", None),
    ("`<changeme>` is documented, see <https://example.com/x>",
     "`<changeme>` is documented, see https://example.com/x"),   # autolink renders bare
    ("the `<why>` template was pasted and then filled in: values are test-only", None),
    # a bare <changeme> is an HTML tag: GitHub drops it, so does the reader's view
    ("<changeme> is the chart's documented install-time placeholder",
     "is the chart's documented install-time placeholder"),
])
def test_a_reason_that_mentions_angle_brackets_is_still_a_reason(written, shown):
    """The returned reason is the text the reviewer sees on the PR page."""
    got = parse_bypass_tag(f"bypass-lint: x\nreason: {written}\n", "x")
    assert got == (shown or written)


def test_the_reason_is_its_own_line_not_the_rest_of_the_body():
    """Before #4442 the reason ran on to the next blank line, so an empty
    ``reason:`` swallowed the following section as its text."""
    assert parse_bypass_tag(GOOD + "more prose in the same paragraph\n", "x") == REASON


def test_paragraph_lines_are_what_a_reader_sees():
    body = ("a <span title='x'>b</span> `c` ![img](i.png) ~~gone~~\r\nnext\n\n"
            "- item\n\n```\nfenced\n```\n")
    assert top_level_paragraph_lines(body) == [["a b `c`  ", "next"]]


def test_without_markdown_it_no_bypass_is_granted(monkeypatch, capsys):
    """Fail-closed: no parser means nothing is known to be visible; never a
    regex fallback (that is the design two review rounds killed)."""
    monkeypatch.setattr(_lint_helpers, "_MARKDOWN", None)
    monkeypatch.setitem(sys.modules, "markdown_it", None)
    assert parse_bypass_tag(GOOD, "x") is None
    assert "markdown-it-py is not installed" in capsys.readouterr().err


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


def _called_name(func) -> str | None:
    """``parse_bypass_tag`` for ``parse_bypass_tag(...)`` and for any
    ``<expr>.parse_bypass_tag(...)`` (module import, alias)."""
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def call_sites_in_source(text: str, filename: str):
    """``(static {(name, filename)}, {filename} if a name is computed)``."""
    tree = ast.parse(text)
    consts = _module_str_constants(tree)
    static, dynamic = set(), set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _called_name(node.func) == "parse_bypass_tag"):
            continue
        arg = node.args[1] if len(node.args) > 1 else next(
            (k.value for k in node.keywords if k.arg == "lint_name"), None)
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            static.add((arg.value, filename))
        elif isinstance(arg, ast.Name) and arg.id in consts:
            static.add((consts[arg.id], filename))
        else:
            dynamic.add(filename)
    return static, dynamic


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
        s, d = call_sites_in_source(text, path.name)
        static |= s
        dynamic |= d
    return static, dynamic


@pytest.mark.parametrize("src, want", [
    ("parse_bypass_tag(b, 'lit')", ({("lit", "f.py")}, set())),
    ("import _lint_helpers as h\nh.parse_bypass_tag(b, 'attr')", ({("attr", "f.py")}, set())),
    ("N = 'const'\nparse_bypass_tag(b, N)", ({("const", "f.py")}, set())),
    ("parse_bypass_tag(b, lint_name='kw')", ({("kw", "f.py")}, set())),
    ("for n in names:\n    parse_bypass_tag(b, n)", (set(), {"f.py"})),
], ids=["literal", "attribute-call", "module-constant", "keyword", "computed"])
def test_call_site_scan_reads_every_call_form(src, want):
    assert call_sites_in_source(src, "f.py") == want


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


import check_codename_leak as _leak  # noqa: E402


def _drive_leak(monkeypatch, tmp_path):
    """codename-leak's own TestBypassTag calls the parser, not main()."""
    doc = _leak.REPO_ROOT / "docs" / "x.md"
    monkeypatch.setattr(_leak, "iter_files", lambda paths: [doc])
    monkeypatch.setattr(_leak, "extract_visible_text", lambda paths: {})
    monkeypatch.setattr(_leak, "scan_file_full", lambda fp: [(1, "TD", "TD-42", "TD-42 here")])
    monkeypatch.setattr(sys, "argv", ["prog", "--ci", "--full-scan"])
    return _leak.main()


_UNTESTED_CALLERS = {
    "ad-hoc-git-scripts": _drive_adhoc,
    "bat-ascii-purity": _drive_bat,
    "codename-leak": _drive_leak,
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


# ---------------------------------------------------------------------------
# The parser's dependency reaches every pre-commit hook that runs a caller
# ---------------------------------------------------------------------------
PRECOMMIT = REPO_ROOT / ".pre-commit-config.yaml"


def test_every_hook_running_a_bypass_caller_installs_markdown_it():
    """A `language: python` hook runs in its own env. Without markdown-it-py
    there the parser fails closed, so the hook would silently refuse every
    bypass while CI's pytest (which has the package) stays green."""
    static, dynamic = bypass_call_sites()
    callers = {f for _, f in static} | dynamic
    config = yaml.safe_load(PRECOMMIT.read_text(encoding="utf-8"))
    seen, missing = set(), []
    for repo in config["repos"]:
        for hook in repo.get("hooks", []):
            hit = {f for f in callers if f in str(hook.get("entry", ""))}
            if not hit:
                continue
            seen |= hit
            deps = [str(d).split("==")[0].lower() for d in hook.get("additional_dependencies", [])]
            if "markdown-it-py" not in deps:
                missing.append(hook["id"])
    assert seen == callers, f"callers with no pre-commit hook: {sorted(callers - seen)}"
    assert not missing, f"hooks without markdown-it-py in additional_dependencies: {missing}"
