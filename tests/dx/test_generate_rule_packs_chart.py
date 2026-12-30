"""generate_rule_packs_chart.py: the chart's files/ follow their sources."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest
import yaml

import _lib_consumer_read as cr
import generate_rule_packs_chart as gen

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.usefixtures("da_read_env")


@pytest.fixture
def tree(tmp_path: Path, monkeypatch) -> Path:
    for rel in (cr.CONFIGMAP_RULES.directory, cr.CHART_RULES.directory):
        shutil.copytree(ROOT / rel, tmp_path / rel)
    (tmp_path / "rule-packs").mkdir()
    for path in (ROOT / "rule-packs").glob("*.yaml"):
        shutil.copy(path, tmp_path / "rule-packs")
    monkeypatch.setattr(gen, "_repo_root", lambda: tmp_path)
    return tmp_path


def _run(monkeypatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["generate_rule_packs_chart.py", *args])
    return gen.main()


def test_the_committed_files_match_their_sources(monkeypatch) -> None:
    assert _run(monkeypatch, "--check") == 0


def test_check_names_every_kind_of_drift(tree: Path, monkeypatch, capsys) -> None:
    files = tree / cr.CHART_RULES.directory
    (files / "configmap-rules-redis.yaml").unlink()
    edited = files / "configmap-rules-oracle.yaml"
    edited.write_text(edited.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    (files / "configmap-rules-gone.yaml").write_text("x: 1\n", encoding="utf-8")
    (files / gen.DATA_FILE).write_text("requiredPacks: []\n", encoding="utf-8")
    assert _run(monkeypatch, "--check") == 1
    err = capsys.readouterr().err
    for line in ("redis.yaml: missing", "oracle.yaml: differs", "gone.yaml: its pack is gone",
                 f"{gen.DATA_FILE}: differs"):
        assert line in err
    (files / "configmap-rules-gone.yaml").unlink()
    assert _run(monkeypatch) == 0 and _run(monkeypatch, "--check") == 0


def test_a_refused_target_leaves_the_others_unwritten(tree: Path, monkeypatch) -> None:
    files = tree / cr.CHART_RULES.directory
    stale = files / "configmap-rules-blackbox.yaml"
    stale.write_text("stale\n", encoding="utf-8")
    (files / "configmap-rules-redis.yaml").unlink()
    (files / "configmap-rules-redis.yaml").mkdir()
    try:
        assert _run(monkeypatch) == 2
    except SystemExit as exc:
        assert exc.code == 2
    assert stale.read_text(encoding="utf-8") == "stale\n"


def _edit_reference(tree: Path, old: str, new: str) -> None:
    path = tree / gen.PROMETHEUS_CONFIGMAP
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_a_changed_reference_job_makes_the_chart_stale(tree: Path, monkeypatch, capsys) -> None:
    _edit_reference(tree, 'regex: "db-.+"', 'regex: "team-.+"')
    assert _run(monkeypatch, "--check") == 0   # the reference's own namespaces are not copied
    _edit_reference(tree, "scrape_interval: 10s", "scrape_interval: 20s")
    assert _run(monkeypatch, "--check") == 1
    assert gen.DATA_FILE in capsys.readouterr().err


def test_a_renamed_reference_job_stops_it(tree: Path, monkeypatch, capsys) -> None:
    _edit_reference(tree, 'job_name: "platform-components"', 'job_name: "platform"')
    assert _run(monkeypatch, "--check") == 2
    assert "job 'platform-components'" in capsys.readouterr().err


def test_a_copy_is_declared_and_a_neighbour_is_not() -> None:
    assert cr.is_rule_copy("helm/rule-packs/files/configmap-rules-redis.yaml")
    for rel in ("helm/rule-packs/files/chart-data.yaml", "helm/rule-packs/templates/configmap-rules-x.yaml",
                "helm/rule-packs/files/sub/configmap-rules-x.yaml"):
        assert not cr.is_rule_copy(rel), rel


def test_no_reference_only_value_reaches_the_chart() -> None:
    data = yaml.safe_load((ROOT / cr.CHART_RULES.directory / gen.DATA_FILE).read_text(encoding="utf-8"))
    tenant = data["scrapeConfigs"][0]
    assert not [s for s in tenant["relabel_configs"] if s.get("target_label") == "env"]
    assert "db-" not in str(data["scrapeConfigs"])
