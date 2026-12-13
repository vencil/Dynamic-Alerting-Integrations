"""test_lib_yaml.py — the extracted CRD YAML lib.

Wave 2 of da-tools ROI round 5 hoisted the byte-identical
``write_yaml_crd`` out of ``ops/operator_generate.py`` and
``ops/migrate_to_operator.py`` into the shared ``_lib_yaml`` module.

Coverage:
  * ``write_yaml_crd`` output == ``yaml.dump`` incl. gitops sort_keys.
  * Cross-module identity: both ops tools resolve the shared lib object
    (guards against a future local re-definition silently diverging).
"""
from __future__ import annotations

import yaml as _real_yaml

import _lib_yaml
from _lib_yaml import write_yaml_crd


# ── write_yaml_crd ──────────────────────────────────────────────────────


def test_write_yaml_crd_pyyaml_path(tmp_path):
    """Output == yaml.dump(sort_keys=False)."""
    crd = {"kind": "PrometheusRule", "apiVersion": "v1", "spec": {"z": 1, "a": 2}}
    out = tmp_path / "crd.yaml"
    write_yaml_crd(out, crd)
    expected = _real_yaml.dump(
        crd, default_flow_style=False, sort_keys=False, allow_unicode=True
    )
    assert out.read_text(encoding="utf-8") == expected


def test_write_yaml_crd_gitops_sorts_keys(tmp_path):
    """gitops=True flips sort_keys=True (deterministic GitOps output)."""
    crd = {"kind": "PrometheusRule", "apiVersion": "v1", "spec": {"z": 1, "a": 2}}
    out = tmp_path / "crd.yaml"
    write_yaml_crd(out, crd, gitops=True)
    expected = _real_yaml.dump(
        crd, default_flow_style=False, sort_keys=True, allow_unicode=True
    )
    assert out.read_text(encoding="utf-8") == expected


def test_write_yaml_crd_allows_unicode(tmp_path):
    """allow_unicode=True keeps CJK characters unescaped in the PyYAML path."""
    out = tmp_path / "crd.yaml"
    write_yaml_crd(out, {"名稱": "資料庫"})
    assert "資料庫" in out.read_text(encoding="utf-8")


# ── Cross-module identity: both ops tools use the shared lib ────────────


def test_ops_tools_resolve_shared_lib_objects():
    """operator_generate + migrate_to_operator import the lib's function —
    no local shadow copy that could silently diverge again."""
    import operator_generate
    import migrate_to_operator

    assert operator_generate.write_yaml_crd is _lib_yaml.write_yaml_crd
    assert migrate_to_operator.write_yaml_crd is _lib_yaml.write_yaml_crd
