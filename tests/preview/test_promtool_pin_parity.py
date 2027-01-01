"""Promtool pin gate — every promtool is the deployed Prometheus release (#657 PR-D2, #4958).

The would-fire verdict (`firing` / `inactive` / `error`) is read from
promtool's JUnit report (`test rules --junit`: which of the two opposite test
groups passed, #3611), which is version-bound; the rule-pack gate,
nightly-vm-replay and the recipe-preview IMAGE all run a
promtool, and a skew between them would classify a verdict differently from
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
_REBUILT_GOMOD = _REPO / "components" / "da-tools" / "app" / "rebuilt" / "promtool" / "go.mod"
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


def test_the_rebuilt_promtool_is_built_from_the_pinned_release() -> None:
    """Prometheus 3.17.0 is Go module v0.317.0 (v3 releases are tagged v0.3MM.P)."""
    found = re.findall(r"^\s*(?:require\s+)?github\.com/prometheus/prometheus (v\S+)",
                       _REBUILT_GOMOD.read_text(encoding="utf-8"), re.MULTILINE)
    major, minor, patch = _pin()["PROMTOOL_VERSION"].split(".")
    want = f"v0.{major}{int(minor):02d}.{patch}"
    assert found == [want], (
        f"the recipe-preview image rebuilds promtool from {found}, but the pin is {want}. "
        "If the new release's own promtool passes Trivy, stop rebuilding it; the header of "
        "components/da-tools/app/rebuilt/build.sh says how. If not, bump the two together.")


def test_both_image_arches_are_pinned() -> None:
    """Multi-arch: the recipe-preview image downloads the arm64 tarball too,
    and verifies it against its own pinned digest (no unverified download)."""
    pin = _pin()
    for key in ("PROMTOOL_SHA256", "PROMTOOL_ARM64_SHA256"):
        assert re.fullmatch(r"[0-9a-f]{64}", pin.get(key, "")), (key, pin.get(key))
    assert pin["PROMTOOL_SHA256"] != pin["PROMTOOL_ARM64_SHA256"]


@pytest.mark.parametrize("workflow", _WORKFLOWS)
def test_each_workflow_installs_promtool_from_the_pin(workflow: str) -> None:
    doc = yaml.safe_load((_REPO / ".github" / "workflows" / workflow).read_text(encoding="utf-8"))
    installs = [step for job in doc["jobs"].values() for step in job.get("steps") or []
                if step.get("uses") == "./.github/actions/install-tool"
                and (step.get("with") or {}).get("tool") == "promtool"]
    assert installs, (
        f"{workflow} no longer installs promtool through ./.github/actions/install-tool "
        "(toolchain/promtool.env) — whatever it runs instead is not the pinned release")


def test_the_recipe_preview_image_installs_promtool_from_the_pin() -> None:
    """The image cannot use the action: it COPYs the pin file and sources it,
    picking the digest of the arch buildx builds for."""
    df = _DOCKERFILE.read_text(encoding="utf-8")
    assert "COPY toolchain/promtool.env " in df
    # The verified release is what the shipped promtool is rebuilt from and
    # compared with (components/da-tools/app/rebuilt/build.sh).
    assert 'RUN sh /rebuilt/build.sh promtool /upstream/promtool "${TARGETARCH}" /promtool' in df
    for needle in ('"${PROMTOOL_SHA256}"', '"${PROMTOOL_ARM64_SHA256}"', "v${PROMTOOL_VERSION}/"):
        assert needle in df, f"recipe-preview Dockerfile no longer reads {needle} from the pin"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
