"""No lint takes its exemptions from the PR description (#4887).

Exemptions live in the repository — ``lint-exemptions.toml`` and, for the
portal ESLint ratchet, ``tools/portal/eslint-directive-baseline.json`` — where
the diff that adds one is the diff a reviewer approves. A PR-description
``bypass-lint:`` block was a second channel: it never reached the git history,
needed a Markdown renderer to say what the page showed (#4442), and a CI
re-run read the description of the event that started it, not the current one.

This holds the channel closed where it would be reopened: the tools, the
workflows that hand them the description, and the hook and make wiring.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Where a reader of the PR description would have to appear.
SCANNED = ("scripts/", ".github/workflows/", ".pre-commit-config.yaml", "Makefile",
           "make/", "components/da-tools/app/")

#: The shapes that carry or parse it.
TOKENS = ("PR_BODY", "pull_request.body", "toJSON(github.event.pull_request",
          "--pr-body-file", "bypass-lint", "parse_bypass_tag")


def _scanned_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--", *SCANNED], cwd=REPO_ROOT,
                         capture_output=True, check=True, timeout=60).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def test_the_scan_sees_the_tree() -> None:
    files = _scanned_files()
    assert ".github/workflows/ci.yml" in files and ".pre-commit-config.yaml" in files
    assert any(p.startswith("scripts/tools/lint/") for p in files)


@pytest.mark.parametrize("token", TOKENS)
def test_nothing_reads_the_pr_description(token: str) -> None:
    hits = []
    for rel in _scanned_files():
        try:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, IsADirectoryError):
            continue
        hits += [f"{rel}:{n}" for n, line in enumerate(text.splitlines(), 1) if token in line]
    assert not hits, (
        f"{token!r} is back — lint exemptions are written into the repository "
        f"(lint-exemptions.toml; portal ESLint: make eslint-suppressions), not the "
        f"PR description (#4887): {hits}")
