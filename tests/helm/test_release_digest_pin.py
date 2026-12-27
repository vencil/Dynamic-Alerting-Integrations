"""A published chart runs the digests its release scanned (ADR-505).

release_publish.py pin-charts writes the digests into Chart.yaml; the templates
append them to every first-party image left exactly as published.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
import yaml

import _helm
from _render_baseline import baseline_args
import release_publish as rp

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.needs_helm
DIGESTS = {image: "sha256:" + f"{n:x}" * 64 for n, image in enumerate(rp.IMAGES, 1)}
OWN = re.compile(r"ghcr\.io/vencil/([a-z-]+):([^@\s\"]+)(?:@(\S+))?")
TENANT_API = ["--set", "writeBack.mode=direct", "--set", "writeBack.directAcknowledgeNotDelivered=true",
              "--set", "confDir.type=pvc"]
#: chart → (arguments that render every first-party container, the images it runs)
CASES = {
    "threshold-exporter": ([*baseline_args("threshold-exporter"), "--set", "configValidation.enabled=true"], {"threshold-exporter", "da-tools"}),
    "da-portal": ([], {"da-portal"}),
    "tenant-api": (TENANT_API, {"tenant-api", "da-portal", "da-tools", "recipe-preview"}),
}


@pytest.fixture
def pinned(tmp_path: Path) -> Path:
    for chart in rp.CHARTS:
        shutil.copytree(ROOT / "helm" / chart, tmp_path / "helm" / chart)
    rp.pin_charts(DIGESTS, tmp_path)
    return tmp_path / "helm"


def _images(chart: Path, *args: str) -> "dict[str, set[str | None]]":
    out: "dict[str, set[str | None]]" = {}
    text = _helm.render(chart, *args, check=True).stdout
    for doc in yaml.safe_load_all(text):
        for ref in _refs(doc):
            found = OWN.fullmatch(ref)
            if found:
                out.setdefault(found.group(1), set()).add(found.group(3))
    return out


def _refs(node):
    if isinstance(node, dict):
        if isinstance(node.get("image"), str):
            yield node["image"]
        for value in node.values():
            yield from _refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _refs(value)


def test_the_cases_are_the_released_charts() -> None:
    assert set(CASES) == set(rp.CHARTS)


@pytest.mark.parametrize("chart", rp.CHARTS)
def test_every_first_party_image_runs_the_released_digest(pinned: Path, chart: str) -> None:
    args, images = CASES[chart]
    assert _images(pinned / chart, *args) == {i: {DIGESTS[i]} for i in images}


@pytest.mark.parametrize("chart", rp.CHARTS)
def test_an_unpinned_chart_runs_by_tag(chart: str) -> None:
    args, images = CASES[chart]
    assert _images(ROOT / "helm" / chart, *args) == {i: {None} for i in images}


@pytest.mark.parametrize("change", ["image.tag=v2.9.0", "image.repository=registry.example/x"])
def test_another_tag_or_a_mirror_is_not_given_the_digest(pinned: Path, change: str) -> None:
    text = _helm.render(pinned / "da-portal", "--set", change, check=True).stdout
    assert "@sha256" not in text


def test_an_operators_own_digest_wins(pinned: Path) -> None:
    own = "sha256:" + "f" * 64
    got = _images(pinned / "tenant-api", *TENANT_API, "--set", f"generator.image.digest={own}")
    assert got["da-tools"] == {own} and got["recipe-preview"] == {DIGESTS["recipe-preview"]}


def test_a_tree_is_pinned_once(pinned: Path) -> None:
    with pytest.raises(rp.CallerError, match="already has annotations"):
        rp.pin_charts(DIGESTS, pinned.parent)
