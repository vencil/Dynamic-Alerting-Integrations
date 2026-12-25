"""The steps docs/adr/threshold-journey.md shows agree with each other (#5165).

The page follows one threshold from the config file to the notification and
quotes the files under ``tests/fixtures/threshold-journey/``
(``doc-quote-check`` holds the quotes). What ties the files together:

* conf.d → metrics.txt: ``threshold_journey_test.go``, the exporter itself;
* metrics.txt → the alerts: ``tests/rulepacks/threshold-journey_test.yaml``
  (promtool) feeds the rows of metrics.txt to the shipped rules. Here: its
  rows are those rows.
* conf.d → alertmanager.golden.yml: here, by the route generator;
* the defaults table of step 2: here, by ``da-guard``.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
JOURNEY = REPO / "tests/fixtures/threshold-journey"
PROMTOOL_TEST = REPO / "tests/rulepacks/threshold-journey_test.yaml"
GENERATOR = REPO / "scripts/tools/ops/generate_alertmanager_routes.py"
KEY = "mysql_connection_usage_percent"


def test_the_rules_are_fed_what_the_exporter_serves():
    served = dict(line.rsplit(" ", 1) for line in
                  (JOURNEY / "metrics.txt").read_text(encoding="utf-8").splitlines())
    [case] = yaml.safe_load(PROMTOOL_TEST.read_text(encoding="utf-8"))["tests"]
    fed = {s["series"]: s["values"].split("x")[0] for s in case["input_series"]
           if s["series"].startswith("user_threshold{")}
    assert fed == served


def test_the_alertmanager_config_is_what_the_generator_writes(tmp_path):
    out = tmp_path / "alertmanager.yml"
    cmd = [sys.executable, str(GENERATOR), "--config-dir", str(JOURNEY / "conf.d"),
           "--output-alertmanager", "-o", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       timeout=120, check=False)
    assert r.returncode == 0, r.stderr
    golden = JOURNEY / "alertmanager.golden.yml"
    assert out.read_text(encoding="utf-8") == golden.read_text(encoding="utf-8"), (
        f"write the generator's output to {golden.relative_to(REPO)} and check that "
        f"docs/adr/threshold-journey.md still describes it")


def _threshold(tree: Path, tenant: str) -> float:
    guard = os.environ.get("DA_GUARD_BINARY") or shutil.which("da-guard")
    if not guard:
        pytest.skip("needs da-guard ($DA_GUARD_BINARY)")
    r = subprocess.run([guard, "effective", "--config-dir", str(tree)], capture_output=True,
                       text=True, encoding="utf-8", timeout=60, check=False)
    assert r.returncode == 0, r.stderr
    return float(json.loads(r.stdout)["tenants"][tenant]["effective_config"][KEY])


def test_the_defaults_table_lists_what_each_level_gives(tmp_path):
    """Step 2: take the levels away one at a time, from the tenant's up."""
    tree = tmp_path / "conf.d"
    shutil.copytree(JOURNEY / "conf.d", tree)
    values = [_threshold(tree, "shop")]
    shop = tree / "finance/shop.yaml"
    shop.write_text("tenants:\n  shop: {}\n", encoding="utf-8")
    values.append(_threshold(tree, "shop"))
    (tree / "finance/_defaults.yaml").unlink()
    values.append(_threshold(tree, "shop"))
    for page in ("threshold-journey.md", "threshold-journey.en.md"):
        text = (REPO / "docs/adr" / page).read_text(encoding="utf-8")
        table = re.search(r"\n\|---\|---\|\n((?:\|.*\n){3})", text)
        assert table, f"{page}: no three-row table in step 2"
        # The value cell; the row in use has it in bold with a note after it.
        shown = [float(re.match(r"\W*(\d+)", row.split("|")[2]).group(1))
                 for row in table.group(1).splitlines()]
        assert shown == values[::-1], page
