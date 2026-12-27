"""Every documented LogsQL request carries a time range.

helm/victorialogs sets `-search.maxQueryTimeRange` (7d), and a query without a
range spans all of time, so the store answers 400. Grafana always sends a
range; a `wget` / `curl` line copied from a page does not unless it says so.

The rule read here: a line with `/select/logsql/query?query=` also has
`_time:`, or both `start=` and `end=` (one alone leaves the other end open).
`query=...` is a placeholder, not a request to copy.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
_REQUEST = "/select/logsql/query?query="


def _has_range(line: str) -> bool:
    return "_time:" in line or ("start=" in line and "end=" in line)


def _requests() -> list[tuple[str, int, str]]:
    files = subprocess.run(
        ["git", "ls-files", "docs/*.md", "helm/*.md", "helm/*/templates/NOTES.txt"],
        cwd=_REPO, capture_output=True, text=True, encoding="utf-8",
        check=True, timeout=60).stdout.split()
    return [(f, n, line) for f in files
            for n, line in enumerate((_REPO / f).read_text(encoding="utf-8").splitlines(), 1)
            if _REQUEST in line and f"{_REQUEST}..." not in line]


def test_the_store_still_limits_the_range() -> None:
    values = yaml.safe_load((_REPO / "helm/victorialogs/values.yaml").read_text(encoding="utf-8"))
    assert values["search"]["maxQueryTimeRange"], "no limit any more: drop this module"


@pytest.mark.parametrize("line, ok", [
    ("/select/logsql/query?query=log_type:x&limit=1", False),
    ("/select/logsql/query?query=log_type:x&start=5m", False),
    ("/select/logsql/query?query=_time:1h%20log_type:x", True),
    ("/select/logsql/query?query=x&start=1h&end=now", True),
])
def test_the_rule(line: str, ok: bool) -> None:
    assert _has_range(line) is ok


def test_documented_requests_carry_a_time_range() -> None:
    found = _requests()
    assert found, "no documented LogsQL request found: the scan is broken"
    bad = [f"{f}:{n}" for f, n, line in found if not _has_range(line)]
    assert not bad, f"LogsQL requests the store refuses with 400: {bad}"
