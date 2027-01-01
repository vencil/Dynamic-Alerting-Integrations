"""The Alertmanager capacity table and the reference deployment say the same limit.

docs/benchmarks.md §3 (and its English twin) marks the rows the reference
deployment's default covers. Change the limit in the deployment, or a number in
one language only, and the table recommends something nobody measured.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
_PAGES = {"docs/benchmarks.md": ("### Alertmanager 記憶體", "參考部署的預設"),
          "docs/benchmarks.en.md": ("### Alertmanager memory", "the reference deployment's default")}


def _alertmanager() -> dict:
    docs = yaml.safe_load_all((ROOT / "k8s/03-monitoring/deployment-alertmanager.yaml").read_text(encoding="utf-8"))
    return next(c for d in docs if d and d["kind"] == "Deployment"
                for c in d["spec"]["template"]["spec"]["containers"] if c["name"] == "alertmanager")


def _rows(page: str) -> list[list[str]]:
    """The table's body: tenants, normal operation, peak, limit."""
    section = (ROOT / page).read_text(encoding="utf-8").split(_PAGES[page][0] + "\n", 1)[1].split("\n#", 1)[0]
    rows = [[c.strip() for c in line.strip("|").split("|")]
            for line in section.split("\n") if line.startswith("|")][2:]
    assert rows and all(len(r) == 4 for r in rows), rows
    return rows


@pytest.mark.parametrize("page", list(_PAGES))
def test_the_rows_marked_default_are_the_deployments_limit(page):
    marked = {row[3].split()[0].split("（")[0] for row in _rows(page) if _PAGES[page][1] in row[3]}
    assert marked == {_alertmanager()["resources"]["limits"]["memory"]}


def test_both_languages_give_the_same_numbers():
    zh, en = ([[*r[:3], r[3].split()[0].split("（")[0]] for r in _rows(page)] for page in _PAGES)
    assert zh == en


def test_the_deployment_reclaims_memory_before_the_limit():
    """The table's limits were measured with it on."""
    assert "--auto-gomemlimit" in _alertmanager()["args"]
