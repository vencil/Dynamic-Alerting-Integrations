"""An alert that sends on-call to an internal runbook is named in that runbook.

``runbook_url`` is the page on-call opens. If it does not mention the alert,
they land on a page with no treatment for it. That happened:
``TenantProjectionInvalidAccountId`` pointed at the log aggregation runbook,
which had no word on it.

Only pages under ``docs/internal/`` are held to this: an ADR or an integration
guide explains a subject, it is not organised by alert name.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

import _lib_consumer_read

_REPO = Path(__file__).resolve().parents[2]
_INTERNAL = re.compile(r"/blob/main/(docs/internal/[^#]+\.md)")


def _alerts_by_runbook() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for pack in _lib_consumer_read.RULE_PACKS.files_under(_REPO):
        doc = yaml.safe_load(pack.read_text(encoding="utf-8")) or {}
        for group in doc.get("groups") or []:
            for rule in group.get("rules") or []:
                url = (rule.get("annotations") or {}).get("runbook_url", "")
                m = _INTERNAL.search(url)
                if "alert" in rule and m:
                    out.setdefault(m.group(1), []).append(rule["alert"])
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
