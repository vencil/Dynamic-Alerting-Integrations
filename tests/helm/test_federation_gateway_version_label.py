"""test_federation_gateway_version_label.py — the version label follows the pinned Envoy (#1243)

The chart carries no ``appVersion``: it only restated ``image.tag``, and a
Renovate tag bump moves ``image.tag`` but cannot move ``appVersion``. With no
``appVersion``, ``.Chart.AppVersion`` renders ``""``, so the common labels take
``app.kubernetes.io/version`` from ``image.tag`` instead. ``helm lint`` passes
with an empty label, which is why this is pinned by a render.

Gated on the helm CLI (same split as test_federation_inflight_limit.py).
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

_CHART = "helm/federation-gateway"
_LABEL = "app.kubernetes.io/version"

_needs_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="helm CLI not on PATH")


@pytest.fixture(scope="module")
def repo_root() -> Path:
    return Path(__file__).parent.parent.parent


def _labels(repo_root: Path, *extra: str) -> list[str]:
    out = subprocess.run(
        ["helm", "template", "t", _CHART, *extra],
        cwd=repo_root, capture_output=True, text=True, encoding="utf-8",
        timeout=120, check=True,
    ).stdout
    found = []
    for doc in yaml.safe_load_all(out):
        if not doc:
            continue
        labels = (doc.get("metadata") or {}).get("labels") or {}
        if _LABEL in labels:
            found.append(labels[_LABEL])
    return found


@_needs_helm
def test_the_version_label_is_the_pinned_envoy_version(repo_root: Path):
    values = yaml.safe_load((repo_root / _CHART / "values.yaml").read_text(encoding="utf-8"))
    tag = values["image"]["tag"]
    assert tag.startswith("distroless-v"), tag
    labels = _labels(repo_root)
    assert labels, "no rendered object carries the version label"
    assert set(labels) == {tag.removeprefix("distroless-")}


@_needs_helm
def test_the_version_label_moves_with_image_tag(repo_root: Path):
    """A tag bump is the only edit Renovate makes; the label has to follow it."""
    assert set(_labels(repo_root, "--set", "image.tag=distroless-v9.8.7")) == {"v9.8.7"}


@_needs_helm
def test_the_version_label_is_a_valid_label_value_for_any_tag(repo_root: Path):
    """A label value must start and end alphanumeric; a legal custom tag need not."""
    assert set(_labels(repo_root, "--set", "image.tag=distroless-v1.38.9_")) == {"v1.38.9"}
    assert set(_labels(repo_root, "--set", "image.tag=distroless-.v1.38.9.")) == {"v1.38.9"}
