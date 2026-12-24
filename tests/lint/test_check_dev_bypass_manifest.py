"""Self-test for check_dev_bypass_manifest.py (ADR-303 Layer 4).

Verifies the deploy-time guard flags the tenant-api dev-auth-bypass switch in
helm/k8s manifests, allows comment mentions, and ignores other dirs.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import check_dev_bypass_manifest as guard  # noqa: E402


def _write(root: Path, rel: str, content: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def test_flags_env_var_in_helm_template(tmp_path: Path):
    _write(
        tmp_path,
        "helm/tenant-api/templates/deployment.yaml",
        'env:\n  - name: TA_DEV_BYPASS_AUTH\n    value: "true"\n',
    )
    v = guard.find_violations(tmp_path)
    assert len(v) == 1
    assert "deployment.yaml" in v[0][0]


def test_flags_preview_env_var_in_a_chart(tmp_path: Path):
    # #657 parity: recipe-preview's PREVIEW_DEV_BYPASS_AUTH must be caught too.
    # The service no longer reads it (#1040), but an image from before that
    # did; setting it is never legitimate.
    _write(
        tmp_path,
        "helm/tenant-api/templates/deployment.yaml",
        'env:\n  - name: PREVIEW_DEV_BYPASS_AUTH\n    value: "true"\n',
    )
    v = guard.find_violations(tmp_path)
    assert len(v) == 1
    assert "deployment.yaml" in v[0][0]


def test_flags_flag_form_in_k8s_manifest(tmp_path: Path):
    _write(tmp_path, "k8s/99-custom/deploy.yaml", "args: [--dev-bypass-auth]\n")
    assert len(guard.find_violations(tmp_path)) == 1


@pytest.mark.parametrize("rel", [
    "helm/tenant-api/templates/_helpers.tpl",
    "helm/tenant-api/templates/env.yml",
    "helm/tenant-api/files/env.json",
    "helm/tenant-api/files/entrypoint",
    "helm/tenant-api/templates/notes.md",
    "k8s/01/kustomize.env",
])
def test_any_file_of_a_deploy_tree_is_read(tmp_path: Path, rel: str):
    # #5126: only .yaml/.yml was read, while a chart also renders its .tpl
    # files and whatever .Files.Get names.
    _write(tmp_path, rel, "TA_DEV_BYPASS_AUTH=true\n")
    assert [v[0] for v in guard.find_violations(tmp_path)] == [rel]


def test_prose_about_the_switch_is_allowed(tmp_path: Path):
    _write(tmp_path, "helm/tenant-api/README.md", "Never set `TA_DEV_BYPASS_AUTH`.\n")
    assert guard.find_violations(tmp_path) == []


def test_a_byte_that_is_not_utf8_hides_nothing(tmp_path: Path):
    p = tmp_path / "k8s" / "x.yaml"
    p.parent.mkdir()
    p.write_bytes(b"a: \xff\nargs: [--dev-bypass-auth]\n")
    assert len(guard.find_violations(tmp_path)) == 1


def test_clean_manifest_passes(tmp_path: Path):
    _write(
        tmp_path,
        "helm/tenant-api/values.yaml",
        "replicaCount: 1\nimage:\n  tag: v2.8.0\n",
    )
    assert guard.find_violations(tmp_path) == []


def test_comment_mention_allowed(tmp_path: Path):
    _write(
        tmp_path,
        "helm/tenant-api/values.yaml",
        "# NEVER set TA_DEV_BYPASS_AUTH here — local dev only\nreplicaCount: 1\n",
    )
    assert guard.find_violations(tmp_path) == []


def test_ignores_non_scanned_dirs(tmp_path: Path):
    _write(tmp_path, "docs/foo.yaml", "name: TA_DEV_BYPASS_AUTH\n")
    assert guard.find_violations(tmp_path) == []


# ---------------------------------------------------------------------------
# main() exit-code contract. Both the pre-commit hook and the CI Lint job
# invoke this script with --ci, so the HARD block depends on: clean => 0,
# findings under --ci => 1. Without --ci it stays advisory (0) so a bare
# local run never blocks unexpectedly.
# ---------------------------------------------------------------------------
def test_main_clean_returns_zero(monkeypatch, capsys):
    monkeypatch.setattr(guard, "find_violations", lambda: [])
    monkeypatch.setattr(sys, "argv", ["prog", "--ci"])
    assert guard.main() == 0
    assert "OK" in capsys.readouterr().out


def test_main_ci_blocks_on_violation(monkeypatch, capsys):
    monkeypatch.setattr(
        guard,
        "find_violations",
        lambda: [("helm/tenant-api/templates/deployment.yaml", 3, "TA_DEV_BYPASS_AUTH")],
    )
    monkeypatch.setattr(sys, "argv", ["prog", "--ci"])
    assert guard.main() == 1
    out = capsys.readouterr().out
    assert "Layer 4" in out
    assert "deployment.yaml" in out


def test_main_without_ci_is_advisory(monkeypatch):
    monkeypatch.setattr(
        guard,
        "find_violations",
        lambda: [("k8s/99-custom/deploy.yaml", 1, "--dev-bypass-auth")],
    )
    monkeypatch.setattr(sys, "argv", ["prog"])
    assert guard.main() == 0
