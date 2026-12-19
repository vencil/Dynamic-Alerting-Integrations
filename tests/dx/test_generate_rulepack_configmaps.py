"""Tests for generate_rulepack_configmaps.py — configmap generator (PR3-pre-2).

Pinned contracts
----------------
1. **Split**: record-only groups → `<pack>-recording.yml`; alert-bearing
   groups → `<pack>-alert.yml`.
2. **Metadata**: ConfigMap name/namespace/labels/data-key naming match the
   layout consumed by deployment-prometheus.yaml's projected volume.
3. **Round-trip fidelity**: the generated configmap's rules are SEMANTICALLY
   identical to the source groups (no rule lost/altered).
4. **--check**: a stale configmap is flagged; a freshly-generated one passes;
   a configmap with no source pack (an orphan) is flagged.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
import yaml


import generate_rulepack_configmaps as gen  # noqa: E402
import _rulepack_sync as sync  # noqa: E402

_SRC = {
    "groups": [
        {"name": "t-normalization", "interval": "15s", "rules": [
            {"record": "tenant:x:rate", "expr": "rate(x[5m])"}]},
        {"name": "t-threshold-normalization", "interval": "15s", "rules": [
            {"record": "tenant:alert_threshold:x", "expr": "max by(tenant) (user_threshold{metric=\"x\"})"}]},
        {"name": "t-alerts", "rules": [
            {"alert": "XHigh", "expr": "tenant:x:rate > on(tenant) tenant:alert_threshold:x",
             "labels": {"severity": "warning", "tenant": "{{ $labels.tenant }}"},
             "annotations": {"summary": "x high", "summary_zh": "x 高"}}]},
    ]
}


def test_split_recording_vs_alert():
    cm = gen.build_configmap("t", _SRC)
    assert set(cm["data"]) == {"t-recording.yml", "t-alert.yml"}
    rec = yaml.safe_load(cm["data"]["t-recording.yml"])
    alr = yaml.safe_load(cm["data"]["t-alert.yml"])
    rec_groups = {g["name"] for g in rec["groups"]}
    alr_groups = {g["name"] for g in alr["groups"]}
    assert rec_groups == {"t-normalization", "t-threshold-normalization"}
    assert alr_groups == {"t-alerts"}


def test_metadata():
    cm = gen.build_configmap("redis", _SRC)
    assert cm["metadata"]["name"] == "prometheus-rules-redis"
    assert cm["metadata"]["namespace"] == "monitoring"
    assert cm["metadata"]["labels"] == {"app": "prometheus", "rule-pack": "redis"}


def test_round_trip_semantic_fidelity():
    """Generated configmap rules == source rules (semantically)."""
    cm = gen.build_configmap("t", _SRC)
    gen_groups = []
    for v in cm["data"].values():
        gen_groups.extend(yaml.safe_load(v)["groups"])
    src_map = sync._extract(_SRC["groups"])
    gen_map = sync._extract(gen_groups)
    assert sync._diff_maps(src_map, gen_map) == []


def test_check_detects_stale(tmp_path, monkeypatch):
    (tmp_path / "rule-packs").mkdir()
    (tmp_path / "k8s" / "03-monitoring").mkdir(parents=True)
    (tmp_path / "rule-packs" / "rule-pack-t.yaml").write_text(yaml.dump(_SRC), encoding="utf-8")
    monkeypatch.setattr(gen, "_repo_root", lambda: tmp_path)

    # No committed configmap yet → drift (missing everything).
    monkeypatch.setattr(sys, "argv", ["g", "--check"])
    assert gen.main() == 1

    # Generate it, then --check passes.
    monkeypatch.setattr(sys, "argv", ["g"])
    assert gen.main() == 0
    monkeypatch.setattr(sys, "argv", ["g", "--check"])
    assert gen.main() == 0


def test_check_names_a_missing_copy_of_a_pack_with_no_rules(tmp_path, monkeypatch, capsys):
    """A pack with no rules has nothing to compare: its missing copy is named
    all the same (Prometheus would mount nothing for it)."""
    (tmp_path / "rule-packs").mkdir()
    (tmp_path / "k8s" / "03-monitoring").mkdir(parents=True)
    (tmp_path / "rule-packs" / "rule-pack-t.yaml").write_text("groups: []\n", encoding="utf-8")
    monkeypatch.setattr(gen, "_repo_root", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["g", "--check"])
    assert gen.main() == 1
    assert "configmap-rules-t.yaml is missing" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["g"])
    assert gen.main() == 0
    monkeypatch.setattr(sys, "argv", ["g", "--check"])
    assert gen.main() == 0


def test_check_refuses_an_orphan_configmap(tmp_path, monkeypatch, capsys):
    """A rules ConfigMap with no rule-packs/ source is drift: it would be
    deployed while no source owns it, and the pack counters used to count it
    as a pack of its own."""
    (tmp_path / "rule-packs").mkdir()
    out = tmp_path / "k8s" / "03-monitoring"
    out.mkdir(parents=True)
    (tmp_path / "rule-packs" / "rule-pack-t.yaml").write_text(yaml.dump(_SRC), encoding="utf-8")
    monkeypatch.setattr(gen, "_repo_root", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["g"])
    assert gen.main() == 0
    (out / "configmap-rules-ghost.yaml").write_text(
        (out / "configmap-rules-t.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["g", "--check"])
    assert gen.main() == 1
    assert "configmap-rules-ghost.yaml has no source" in capsys.readouterr().out


def test_check_compares_a_yml_pack_and_names_an_undeclared_yaml(tmp_path, monkeypatch, capsys):
    """#3471: the packs are the declaration's (rule-pack-*.yaml|yml). A `.yml`
    pack's copy is compared like any other; a YAML beside the packs that is
    neither a pack nor declared is named, rc 2."""
    rp = tmp_path / "rule-packs"
    rp.mkdir()
    (tmp_path / "k8s" / "03-monitoring").mkdir(parents=True)
    (rp / "rule-pack-t.yml").write_text(yaml.dump(_SRC), encoding="utf-8")
    monkeypatch.setattr(gen, "_repo_root", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["g"])
    assert gen.main() == 0
    drifted = yaml.safe_load(yaml.dump(_SRC))
    drifted["groups"][0]["rules"][0]["expr"] = "rate(x[10m])"
    (rp / "rule-pack-t.yml").write_text(yaml.dump(drifted), encoding="utf-8")
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["g", "--check"])
    assert gen.main() == 1
    assert "content differs" in capsys.readouterr().out
    (rp / "stray.yaml").write_text("groups: []\n", encoding="utf-8")
    assert gen.main() == 2
    assert "stray.yaml" in capsys.readouterr().err


def test_pack_filter_scopes_to_one(tmp_path, monkeypatch):
    """--pack restricts (re)generation to named pack(s) — ADR-024 pilot scoping.

    A pilot must regenerate ONLY its pack without disturbing deferred packs.
    """
    (tmp_path / "rule-packs").mkdir()
    (tmp_path / "k8s" / "03-monitoring").mkdir(parents=True)
    (tmp_path / "rule-packs" / "rule-pack-alpha.yaml").write_text(yaml.dump(_SRC), encoding="utf-8")
    (tmp_path / "rule-packs" / "rule-pack-beta.yaml").write_text(yaml.dump(_SRC), encoding="utf-8")
    monkeypatch.setattr(gen, "_repo_root", lambda: tmp_path)
    out = tmp_path / "k8s" / "03-monitoring"

    # --pack alpha writes ONLY alpha's configmap, leaving beta absent.
    monkeypatch.setattr(sys, "argv", ["g", "--pack", "alpha"])
    assert gen.main() == 0
    assert (out / "configmap-rules-alpha.yaml").exists()
    assert not (out / "configmap-rules-beta.yaml").exists()

    # Unknown pack name is a hard error (exit 2), not a silent no-op.
    monkeypatch.setattr(sys, "argv", ["g", "--pack", "ghost"])
    assert gen.main() == 2


def test_a_refused_configmap_leaves_the_others_unwritten(tmp_path, monkeypatch, capsys):
    """#3981: every ConfigMap is judged before the first is written. With
    the second one a FIFO (the old bare write blocked on it forever), the
    run is rc 2 naming it, and the first was not written."""
    if not hasattr(os, "mkfifo"):
        pytest.skip("no FIFO on this platform")
    (tmp_path / "rule-packs").mkdir()
    out = tmp_path / "k8s" / "03-monitoring"
    out.mkdir(parents=True)
    for name in ("alpha", "beta"):
        (tmp_path / "rule-packs" / f"rule-pack-{name}.yaml").write_text(
            yaml.dump(_SRC), encoding="utf-8")
    fifo = out / gen.target_name("beta")
    os.mkfifo(fifo)
    monkeypatch.setattr(gen, "_repo_root", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["g"])
    with pytest.raises(SystemExit) as exc:
        gen.main()
    err = capsys.readouterr().err
    assert exc.value.code == 2 and str(fifo) in err, err
    assert len(err.strip().splitlines()) == 1, err
    assert not (out / gen.target_name("alpha")).exists()
