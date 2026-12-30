"""A third-party chart's ``appVersion`` is the image it deploys (#5021 B4).

``helm/victorialogs`` said ``appVersion: v1.50.0`` while ``values.yaml``
deployed ``victoriametrics/victoria-logs:v1.56.0`` — the image moved (Renovate
moves ``image.tag``) and the restatement did not. ``helm list`` / ``helm show
chart`` report appVersion as "what runs", so a stale one misleads the operator
reading it during an incident.

First-party charts (``ghcr.io/vencil/*``) are bound the other way round —
their image tag DERIVES from appVersion — by ``test_image_tag_derivation.py``.
This module covers every other chart under ``helm/``:

  * ``EXACT``: ``Chart.yaml`` appVersion must equal ``values.yaml``
    ``image.tag`` byte for byte.
  * ``OTHERWISE_BOUND``: the chart's appVersion is not the primary image tag,
    and the entry says what binds it instead (or why nothing can).

⛔ Closed set: a third-party chart in neither table is red, so a new chart
cannot ship without someone deciding which kind it is.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
_HELM = _REPO / "helm"
_FIRST_PARTY = "ghcr.io/vencil/"

EXACT = {"victorialogs", "federation-proxy"}

OTHERWISE_BOUND = {
    # tag carries a variant suffix (`0.64.0-distroless-libc`); appVersion is
    # the bare release, bound with the CI / dev-container CLI.
    "vector": "tests/shared/test_vector_pin_parity.py",
    # tag is `nonroot` (a distroless variant, not a version); appVersion is the
    # Python inside it, bound by the registered distroless floor.
    "chargeback-aggregator": "tests/shared/test_toolchain_pin_parity.py",
    # no `image:` block: the MariaDB ref is one `image:` string under
    # `mariadb:`; appVersion names the major line only ("11").
    "mariadb-instance": "appVersion is the MariaDB major line; the full ref "
                        "is a single image string Renovate moves",
    # Envoy; the chart sets no appVersion at all.
    "federation-gateway": "no appVersion",
    # Rules and scrape jobs, no image; stamp_release.py writes its appVersion.
    "rule-packs": "no image",
}


def _charts() -> list[Path]:
    charts = sorted(p.parent for p in _HELM.glob("*/Chart.yaml"))
    assert charts, f"no Chart.yaml under {_HELM}"
    return charts


def _load(path: Path) -> dict:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(doc, dict), f"{path} is not a mapping"
    return doc


def _image(chart: Path) -> dict | None:
    image = _load(chart / "values.yaml").get("image")
    return image if isinstance(image, dict) else None


def _third_party(chart: Path) -> bool:
    image = _image(chart)
    return not (image and str(image.get("repository", "")).startswith(_FIRST_PARTY))


def test_every_third_party_chart_is_classified() -> None:
    third = {c.name for c in _charts() if _third_party(c)}
    unclassified = third - EXACT - set(OTHERWISE_BOUND)
    assert not unclassified, (
        f"third-party chart(s) {sorted(unclassified)} are in neither EXACT nor "
        "OTHERWISE_BOUND: decide whether appVersion must equal values.yaml "
        "image.tag (EXACT) or say what binds it instead")
    stale = (EXACT | set(OTHERWISE_BOUND)) - third
    assert not stale, f"{sorted(stale)} listed here but not a third-party chart under helm/"
    for name, binder in OTHERWISE_BOUND.items():
        if binder.startswith("tests/"):
            assert (_REPO / binder).is_file(), f"{name}: binder {binder} does not exist"


@pytest.mark.parametrize("name", sorted(EXACT))
def test_app_version_is_the_deployed_image_tag(name: str) -> None:
    chart = _HELM / name
    image = _image(chart)
    assert image and image.get("tag"), f"helm/{name}/values.yaml has no image.tag"
    app = str(_load(chart / "Chart.yaml").get("appVersion", ""))
    assert app == str(image["tag"]), (
        f"helm/{name}/Chart.yaml appVersion is {app!r} but values.yaml deploys "
        f"{image.get('repository')}:{image['tag']}. Move appVersion with the "
        "image (and raise the chart `version`: chart-version-bump).")
