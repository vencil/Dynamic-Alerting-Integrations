"""An alert and the internal runbook that treats it point at each other.

``runbook_url`` is the page on-call opens. If it does not mention the alert,
they land on a page with no treatment for it. That happened:
``TenantProjectionInvalidAccountId`` pointed at the log aggregation runbook,
which had no word on it.

The other direction: a page under ``docs/internal/`` with a heading that names
an alert holds its treatment, so that alert's ``runbook_url`` opens that page.
``FederationRevocationReconcileStale`` had its steps in the reconciler runbook
while its ``runbook_url`` opened the ADR.

Only pages under ``docs/internal/`` are held to this: an ADR or an integration
guide explains a subject, it is not organised by alert name.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

import _lib_consumer_read
from _tree import repo_files

_REPO = Path(__file__).resolve().parents[2]
_INTERNAL = re.compile(r"/blob/main/(docs/internal/[^#]+\.md)")
_FENCE = re.compile(r" *(`{3,}|~{3,})(.*)")
_HEADING = re.compile(r" {0,3}#{1,6}[ \t]+(.*)")


def _runbook_urls() -> list[tuple[str, str]]:
    """(alert name, runbook_url or "") of every alert rule in the rule packs."""
    out: list[tuple[str, str]] = []
    for pack in _lib_consumer_read.RULE_PACKS.files_under(_REPO):
        doc = yaml.safe_load(pack.read_text(encoding="utf-8")) or {}
        for group in doc.get("groups") or []:
            for rule in group.get("rules") or []:
                if "alert" in rule:
                    url = (rule.get("annotations") or {}).get("runbook_url", "")
                    out.append((rule["alert"], url))
    return out


def _alerts_by_runbook() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for alert, url in _runbook_urls():
        m = _INTERNAL.search(url)
        if m:
            out.setdefault(m.group(1), []).append(alert)
    return out


def _headings(text: str) -> list[str]:
    """The ATX headings of a page. A ``#`` line inside a code block is a shell
    comment, not a heading."""
    out: list[str] = []
    fence = ""
    for line in text.splitlines():
        m = _FENCE.match(line)
        if fence:
            if m and m.group(1).startswith(fence) and not m.group(2).strip():
                fence = ""
        elif m:
            fence = m.group(1)
        elif h := _HEADING.match(line):
            out.append(h.group(1))
    return out


def test_every_internal_runbook_names_the_alerts_that_point_at_it() -> None:
    by_runbook = _alerts_by_runbook()
    assert by_runbook, "no alert points at docs/internal: the scan is broken"
    missing = []
    for path, alerts in by_runbook.items():
        page = _REPO / path
        assert page.is_file(), f"{alerts} point at {path}, which does not exist"
        text = page.read_text(encoding="utf-8")
        missing += [f"{a} -> {path}" for a in alerts if not re.search(rf"\b{a}\b", text)]
    assert not missing, f"the runbook has nothing on these alerts: {missing}"


def test_an_alert_with_a_runbook_section_points_at_that_runbook() -> None:
    urls = _runbook_urls()
    treated: dict[str, set[str]] = {}
    for page in repo_files(".md"):
        path = page.relative_to(_REPO).as_posix()
        if not path.startswith("docs/internal/"):
            continue
        words = set(re.findall(r"\w+", " ".join(_headings(page.read_text(encoding="utf-8")))))
        for alert in {a for a, _ in urls} & words:
            treated.setdefault(alert, set()).add(path)
    assert treated, "no docs/internal heading names an alert: the scan is broken"
    wrong = []
    for alert, url in urls:
        if alert in treated:
            m = _INTERNAL.search(url)
            if not m or m.group(1) not in treated[alert]:
                wrong.append(f"{alert} -> {url or 'no runbook_url'}, treated in {sorted(treated[alert])}")
    assert not wrong, "runbook_url does not open the page with the treatment:\n" + "\n".join(wrong)


def test_a_comment_in_a_code_block_is_not_a_heading() -> None:
    page = "## Real\n\n1. step\n   - sub\n\n     ```bash\n# SomeAlert\n     ```\n\n~~~\n# Other\n~~~\n### After"
    assert _headings(page) == ["Real", "After"]
