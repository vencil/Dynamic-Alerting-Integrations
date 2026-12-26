"""docs/grafana-dashboards.md leaves two things to the dashboards themselves.

The page lists every dashboard file and tells the reader that what a panel
measures is in the panel's own description. Both statements are checked here
so the page does not need a hand-kept copy of the panels.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_DIR = _REPO / "k8s" / "03-monitoring"
_DASHBOARDS = sorted(p for p in _DIR.glob("*.json")
                     if "panels" in json.loads(p.read_text(encoding="utf-8")))


def _panels(panels: list) -> list:
    out = []
    for panel in panels:
        out += [panel, *_panels(panel.get("panels", []))]
    return out


@pytest.mark.parametrize("page", ["grafana-dashboards.md", "grafana-dashboards.en.md"])
def test_the_page_lists_exactly_the_shipped_dashboards(page):
    text = (_REPO / "docs" / page).read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if line.startswith("| ")]
    listed = [name for row in rows for name in re.findall(r"`([\w-]+\.json)`", row)]
    assert sorted(listed) == [p.name for p in _DASHBOARDS]


@pytest.mark.parametrize("path", _DASHBOARDS, ids=lambda p: p.name)
def test_every_panel_describes_itself(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    missing = [p.get("title") for p in _panels(data["panels"])
               if p.get("type") != "row" and not (p.get("description") or "").strip()]
    assert not missing, f"{path.name}: panels without a description: {missing}"
