"""Self-test for check_tenant_api_comment_history.py.

The tree is clean, so a pattern that matched nothing would be invisible:
each delivery-history shape is fed a comment it must flag, and the comments
tenant-api legitimately carries (a ticket that explains an invariant, a
dependency's version, an ADR anchor) must pass. The lexer is fed the Go
literals that look like comments, so a URL or a HELP string is never read.
"""

from __future__ import annotations

import pytest

import check_tenant_api_comment_history as lint  # noqa: E402
import _lint_exemptions  # noqa: E402


def _go(*body: str) -> str:
    return "\n".join(("package demo", "", *body, "")) + "\n"


@pytest.mark.parametrize("comment", [
    "// PR-10/11: structured (JSON) logging via slog.",
    "// Wire all handler dependencies into a single struct (PR-4/11).",
    "// Pre-PR-9 there were six different shapes for an error response",
    "// handler. Pre-PR each constructor took positional arguments",
    "// For PR-1b-i the only resolver that feeds authz is HeaderResolver",
    "// landed in PR3 of the bundle",
    "// CodeRabbit finding on PR #1682: PutPR resolved the file first",
    "// Split out of writer.go (Cycle 4 refactor)",
    "// v2.5.0 Phase C: Permission-filtered list",
    "// v2.6.0: PR/MR URL in PR mode",
    "//   - v2.6.0: PR-based write-back mode",
    "// **v2.8.0 B-6 PR-2 hardening**: filters the list",
    "// of them (v2.8.0 B-6) — else 403",
    "// v2.8.0 issue #134 — body-content range validation",
    "// Phase B Track C C4 (issue #134). v2.8.0-pre, the batch accepted",
    "// In v2.7.0 this lived inline in main()",
    "// the handler half drives executeBatchOps itself in Phase C",
    "// PR-2 Wave A moved these helpers",
    "// SearchTenants is the v2.8.0 Phase .c C-1 server-side search",
    "// B2 round 3 (B-2): a no-op is not refused",
    "/* PR-6/11: shared post-write flow */",
])
def test_each_history_shape_is_flagged(comment):
    hits = lint.scan_text(_go(comment, "func f() {}"))
    assert hits, f"not flagged: {comment!r}"
    assert {no for no, *_ in hits} == {3}


@pytest.mark.parametrize("comment", [
    "// #4888: an undeclared path parameter read panics the router",
    "// ⛔ THE ROOT READ IS BOUNDED AND SHARED (#2208). It reads",
    "// nested sub-routers in chi v5.2.5: it reports the enclosing mount's pattern",
    "// as its yaml tags spell them (pkg/apis/options/alpha_options.go, v7.15.5).",
    "// ADR-404 §Token: federation token signer.",
    "// TRK-011: the clock is injected",
    "// PR-mode write-back (ADR-301): a feature branch per write",
    "// PRWriteResult contains the result of a PR-mode write operation.",
    "// the PR/MR number in PR mode",
    "// the da-tools:v2.9.0 image does not contain the reconciler script",
    "// phase two of the publish: advance HEAD, then the worktree",
    "// UTF-8 bytes only",
    "// @version        v2.9.25",
])
def test_present_tense_comments_pass(comment):
    assert lint.scan_text(_go(comment, "func f() {}")) == []


def test_literals_are_not_comments():
    src = _go(
        'const help = "PR-10/11: never read // v2.6.0: not a comment"',
        "const raw = `",
        "// PR-3 inside a raw string",
        "`",
        "var r = '\\''",
        'var u = "https://example.com/v2.6.0: path" // present tense',
    )
    assert lint.scan_text(src) == []


def test_line_numbers_survive_raw_strings_and_block_comments():
    src = _go(
        "const raw = `a",
        "b`",
        "/* first",
        " * Cycle 3 refactor",
        " */",
        "// PR-5/11: extracted",
    )
    assert [(no, label) for no, label, *_ in lint.scan_text(src)] == [
        (6, "refactor cycle"),
        (8, "PR-N internal id"),
        (8, "pull-request sequence"),
    ]


def test_the_codename_entries_are_imported_not_copied():
    import check_codename_leak
    for label, pat in lint.PATTERNS:
        if label in lint._CODENAME_LABELS:
            assert (label, pat) in check_codename_leak.PATTERNS


def test_scope_reads_production_and_test_files_but_not_testdata():
    rels = {p.relative_to(lint.REPO_ROOT).as_posix() for p in lint.scope_files()}
    assert "components/tenant-api/cmd/server/main.go" in rels
    assert any(r.endswith("_test.go") for r in rels)
    assert not any("/testdata/" in r for r in rels)
    for rel in rels:
        assert lint.in_exemption_scope(rel), rel


@pytest.mark.parametrize("rel", [
    "components/tenant-api/README.md",
    "components/threshold-exporter/app/main.go",
])
def test_paths_outside_the_scope_are_not_exemptible(rel):
    assert not lint.in_exemption_scope(rel)


def test_the_repository_comments_are_clean(monkeypatch):
    """The tree passes the lint as the hook runs it: through main() with
    --ci, so an entry in lint-exemptions.toml excuses its line here too."""
    monkeypatch.setattr("sys.argv", ["check_tenant_api_comment_history.py", "--ci"])
    assert lint.main() == 0


def _with_entries(monkeypatch, entries):
    real = _lint_exemptions.LintExemptions
    monkeypatch.setattr(lint, "LintExemptions",
                        lambda name, **kw: real(name, entries=entries, **kw))


def test_an_exemption_excuses_its_line_and_a_stale_one_fails(monkeypatch, tmp_path, capsys):
    src = tmp_path / "components" / "tenant-api" / "demo.go"
    src.parent.mkdir(parents=True)
    src.write_text(_go("// rewired in PR-2"), encoding="utf-8")
    monkeypatch.setattr(lint, "REPO_ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["check_tenant_api_comment_history.py", "--ci"])

    entry = _lint_exemptions.Exemption(
        lint="tenant-api-comment-history", path="components/tenant-api/demo.go",
        match="rewired in PR-2", reason="test")
    _with_entries(monkeypatch, [entry])
    assert lint.main() == 0

    _with_entries(monkeypatch, [])
    assert lint.main() == 1
    assert "demo.go:3:" in capsys.readouterr().err

    src.write_text(_go("// present tense"), encoding="utf-8")
    _with_entries(monkeypatch, [entry])
    assert lint.main() == 1
    assert "no longer match" in capsys.readouterr().err


def test_no_file_in_scope_is_a_caller_error(monkeypatch, tmp_path):
    monkeypatch.setattr(lint, "REPO_ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["check_tenant_api_comment_history.py", "--ci"])
    _with_entries(monkeypatch, [])
    assert lint.main() == 2
