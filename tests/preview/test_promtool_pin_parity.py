"""Promtool pin gate — every promtool is the deployed Prometheus release (#657 PR-D2, #4958).

The would-fire verdict (`firing` / `inactive` / `error`) is read from
promtool's JUnit report (`test rules --junit`: which of the two opposite test
groups passed, #3611), which is version-bound; the rule-pack gate and
nightly-vm-replay run a promtool, the recipe-preview IMAGE another, and a skew between them would classify a verdict differently from
what CI validated — a silent correctness drift (promtool verifies an *expr*,
never *which* promtool runs in prod).

Since #5052 there is one pin, ``toolchain/promtool.env``, and every one of
those installs reads it (asserted below); that no file keeps a copy of its
checksum or assigns its version is
``tests/shared/test_toolchain_single_source.py``'s business. What is left
here is the binding no file layout can give:

#4958 binds the pin to the Prometheus the platform DEPLOYS
(``k8s/03-monitoring/deployment-prometheus.yaml``): rules are validated with the
promtool of the Prometheus that will evaluate them, the way
``tests/shared/test_vector_pin_parity.py`` binds the Vector CLI to its image.
Renovate bumps the image (its own ``Prometheus`` group PR) and
``make renovate-fixup`` rewrites the pin from upstream ``sha256sums.txt``; on
that PR, and only there, ci.yml's Lint Rule Packs compares the tarball promtool
with the image's ``/bin/promtool`` byte for byte
(``scripts/ops/check_promtool_matches_image.sh``).

The da-tools and recipe-preview images do not install that tarball: they build
promtool from the Prometheus module ``components/da-read/go.mod`` requires,
which ``tests/ops/test_da_read_prometheus_pin_parity.py`` holds to the same
deployed tag. ``tests/ops/test_promtool_build.py`` is that build's own test.

⚠️ Scope: this makes the platform's REFERENCE deployment consistent. It says
nothing about a BYO customer's Prometheus; the oldest one the rule packs load
on is ``toolchain/prometheus-floor.env``'s, held by its own CI step (#4929).

Pure file parsing — no promtool, no Docker — so it runs in the standard
`Python Tests` job, not just promtool-gated runs.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

import _lib_toolchain  # noqa: E402  (scripts/tools on sys.path: conftest)

_REPO = Path(__file__).resolve().parents[2]
_DOCKERFILE = _REPO / "components" / "recipe-preview" / "Dockerfile"
_PROM_DEPLOYMENT = _REPO / "k8s" / "03-monitoring" / "deployment-prometheus.yaml"
_PROM_DEPLOYMENT_REL = "k8s/03-monitoring/deployment-prometheus.yaml"
#: Every workflow that runs promtool on the rule packs: each
#: installs it from the pin, through the shared action.
_WORKFLOWS = ("ci.yml", "nightly-vm-replay.yaml")


def _pin() -> "dict[str, str]":
    return _lib_toolchain.load("promtool")


def _deployed_prometheus_tag() -> str:
    """The tag of the one prom/prometheus container the manifest deploys.

    Parsed, not grepped: the same Pod runs prometheus-config-reloader, whose
    image also starts with a Prometheus project name."""
    tags = []
    for doc in yaml.safe_load_all(_PROM_DEPLOYMENT.read_text(encoding="utf-8")):
        spec = ((doc or {}).get("spec") or {}).get("template", {}).get("spec", {})
        for container in (spec.get("containers") or []) + (spec.get("initContainers") or []):
            image = str(container.get("image", ""))
            if image.startswith("prom/prometheus:"):
                tags.append(image.split(":", 1)[1].split("@", 1)[0])
    assert len(tags) == 1, f"expected one prom/prometheus image in {_PROM_DEPLOYMENT_REL}, found {tags}"
    return tags[0]


def test_the_pin_is_the_deployed_prometheus_release() -> None:
    """⛔ The load-bearing one (#4958): the promtool that validates the rule packs
    is the release of the Prometheus the platform deploys to evaluate them."""
    tag = _deployed_prometheus_tag()
    m = re.fullmatch(r"v(\d+\.\d+\.\d+)", tag)
    assert m, (
        f"{_PROM_DEPLOYMENT_REL} deploys prom/prometheus:{tag}, not a vX.Y.Z release — "
        f"this gate cannot compare it to the promtool pin.")
    pinned = _pin()["PROMTOOL_VERSION"]
    assert m.group(1) == pinned, (
        f"promtool RUNTIME skew: {_PROM_DEPLOYMENT_REL} deploys Prometheus {tag} but "
        f"toolchain/promtool.env pins promtool {pinned}. Run `make renovate-fixup`: it "
        f"rewrites the pin (version and both sha256, from upstream sha256sums.txt) to "
        f"the deployed release.")


@pytest.mark.parametrize("workflow", _WORKFLOWS)
def test_each_workflow_installs_promtool_from_the_pin(workflow: str) -> None:
    doc = yaml.safe_load((_REPO / ".github" / "workflows" / workflow).read_text(encoding="utf-8"))
    installs = [step for job in doc["jobs"].values() for step in job.get("steps") or []
                if step.get("uses") == "./.github/actions/install-tool"
                and (step.get("with") or {}).get("tool") == "promtool"]
    assert installs, (
        f"{workflow} no longer installs promtool through ./.github/actions/install-tool "
        "(toolchain/promtool.env) — whatever it runs instead is not the pinned release")


def test_the_recipe_preview_image_builds_promtool_from_the_da_read_module() -> None:
    """The image downloads no promtool: a second source would be a second version."""
    df = _DOCKERFILE.read_text(encoding="utf-8")
    assert "COPY components/da-read/go.mod components/da-read/go.sum ./" in df
    assert "github.com/prometheus/prometheus/cmd/promtool /out/promtool" in df
    assert "COPY --from=promtoolbuild /out/promtool /usr/local/bin/promtool" in df
    assert "releases/download" not in df


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
