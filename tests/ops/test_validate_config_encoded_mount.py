"""validate-config on a mounted path-encoded ConfigMap (#4266 D′).

The chart's config-validation CronJob mounts the exporter's ConfigMap; when
the assembly encoded a conf.d tree into it (`team/db-x.yaml` under the key
`team..db-x.yaml`, beside the `.da-confd-encoding` marker), validate-config
decodes it with `da-guard confd-decode` — the exporter's own Go decoder — and
judges the tree. Its verdict must be the one it gives on the original tree;
a key that breaks the encoding is exit 1.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "tools" / "ops" / "validate_config.py"

_TREE = {
    "_defaults.yaml": "defaults:\n  mysql_connections: 80\n",
    "fin/_defaults.yaml": "defaults:\n  mysql_connections: 60\n",
    "fin/t-fin.yaml": "tenants:\n  t-fin:\n    mysql_connections: \"70\"\n",
    "t-root.yaml": "tenants:\n  t-root: {}\n",
}


def _run(conf: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(SCRIPT), "--config-dir", str(conf), "--json"],
        capture_output=True, text=True, encoding="utf-8", env=dict(os.environ), timeout=300)


def _rows(r: subprocess.CompletedProcess) -> dict:
    doc = json.loads(r.stdout)
    rows = doc["checks"] if isinstance(doc, dict) else doc
    return {c["check"]: c["status"] for c in rows}


@pytest.fixture
def trees(tmp_path):
    if not os.environ.get("DA_GUARD_BINARY"):
        pytest.skip("needs DA_GUARD_BINARY (confd-decode)")
    tree, mount = tmp_path / "tree", tmp_path / "mount"
    mount.mkdir()
    for rel, body in _TREE.items():
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / rel).write_text(body, encoding="utf-8")
        (mount / rel.replace("/", "..")).write_text(body, encoding="utf-8")
    (mount / ".da-confd-encoding").write_text("path-v1\n", encoding="utf-8")
    return tree, mount


def test_the_mount_is_judged_as_the_tree(trees):
    tree, mount = trees
    on_tree, on_mount = _run(tree), _run(mount)
    assert "path-encoded ConfigMap mount" in on_mount.stderr, on_mount.stderr
    assert on_mount.returncode == on_tree.returncode, (on_tree.stderr, on_mount.stderr)
    assert _rows(on_mount) == _rows(on_tree)


def test_a_key_that_breaks_the_encoding_is_exit_1(trees):
    _tree, mount = trees
    (mount / "a...b.yaml").write_text("tenants:\n  t-x: {}\n", encoding="utf-8")
    r = _run(mount)
    assert r.returncode == 1, r.stderr
    assert "a...b.yaml" in r.stderr, r.stderr
