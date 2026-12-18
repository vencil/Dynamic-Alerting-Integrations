"""Promtool pin parity gate — recipe-preview Dockerfile vs ci.yml (#657 PR-D2).

The would-fire verdict (`firing` / `inactive` / `error`) is read from
promtool's JUnit report (`test rules --junit`: which of the two opposite test
groups passed, #3611), which is version-bound, and ci.yml's `Preview
would-fire e2e` step re-verifies it against whatever version is pinned. The recipe-preview IMAGE bundles a SHA-pinned promtool; the CI
rule-pack gate (`.github/workflows/ci.yml`) installs its OWN pinned promtool.

If those two pins ever skew, the image could classify a verdict differently from
what CI validated — a silent correctness drift with NO other guard (promtool
verifies an *expr*, never *which* promtool runs in prod). This test fails loudly
the moment the Dockerfile `PROM_VERSION` / amd64 digest diverge from ci.yml's.

#4958 binds the whole family to the Prometheus the platform DEPLOYS
(``k8s/03-monitoring/deployment-prometheus.yaml``): rules are validated with the
promtool of the Prometheus that will evaluate them, the way
``tests/shared/test_vector_pin_parity.py`` binds the Vector CLI to its image.
Renovate bumps the image (its own ``Prometheus`` group PR) and
``make renovate-fixup`` rewrites every promtool copy from upstream
``sha256sums.txt``; on that PR, and only there, ci.yml's Lint Rule Packs
compares the tarball promtool with the image's ``/bin/promtool`` byte for byte
(``scripts/ops/check_promtool_matches_image.sh``).

⚠️ Scope: this makes the platform's REFERENCE deployment consistent. It says
nothing about a BYO customer's Prometheus; the oldest one the rule packs load
on is ``scripts/ops/prometheus-floor.env``'s, held by its own CI step (#4929).

Pure file parsing — no promtool, no Docker — so it runs in the standard
`Python Tests` job, not just promtool-gated runs.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
_DOCKERFILE = _REPO / "components" / "recipe-preview" / "Dockerfile"
_CI_YML = _REPO / ".github" / "workflows" / "ci.yml"
_DEVCONTAINER_SH = _REPO / ".devcontainer" / "install-promtool.sh"
_NIGHTLY_VM_REPLAY = _REPO / ".github" / "workflows" / "nightly-vm-replay.yaml"
_DOCS_CI = _REPO / ".github" / "workflows" / "docs-ci.yaml"
_PROM_DEPLOYMENT = _REPO / "k8s" / "03-monitoring" / "deployment-prometheus.yaml"
_PROM_DEPLOYMENT_REL = "k8s/03-monitoring/deployment-prometheus.yaml"


def _one(pattern: str, text: str, what: str) -> str:
    """Return the single capture group for `pattern`, asserting exactly one match."""
    matches = re.findall(pattern, text, re.MULTILINE)
    assert len(matches) == 1, (
        f"expected exactly one {what} match for /{pattern}/, found {len(matches)}: {matches}"
    )
    return matches[0]


def _ci_version() -> str:
    return _one(r"""^\s*PROM_VERSION=["']?([^\s"'#]+)""",
                _CI_YML.read_text(encoding="utf-8"), "ci.yml PROM_VERSION")


def _ci_sha() -> str:
    return _one(r"^\s*PROM_SHA256=([0-9a-f]{64})",
                _CI_YML.read_text(encoding="utf-8"), "ci.yml PROM_SHA256")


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


def test_files_exist() -> None:
    for p in (_DOCKERFILE, _CI_YML, _DOCS_CI, _PROM_DEPLOYMENT):
        assert p.is_file(), f"missing {p}"


def test_ci_pin_matches_the_deployed_image_tag() -> None:
    """⛔ The load-bearing one (#4958): the promtool that validates the rule packs
    is the release of the Prometheus the platform deploys to evaluate them."""
    tag = _deployed_prometheus_tag()
    m = re.fullmatch(r"v(\d+\.\d+\.\d+)", tag)
    assert m, (
        f"{_PROM_DEPLOYMENT_REL} deploys prom/prometheus:{tag}, not a vX.Y.Z release — "
        f"this gate cannot compare it to the promtool pin.")
    assert m.group(1) == _ci_version(), (
        f"promtool RUNTIME skew: {_PROM_DEPLOYMENT_REL} deploys Prometheus {tag} but "
        f"ci.yml validates the rule packs with promtool {_ci_version()}. Run "
        f"`make renovate-fixup`: it rewrites every promtool pin (version and sha256, from "
        f"upstream sha256sums.txt) to the deployed release.")


def test_docs_ci_promtool_pin_matches_ci() -> None:
    """docs-ci's I-4 runbook smoke test judges customer-facing PromQL with
    promtool; it runs the same release as the rule-pack gate (#1949 asked only
    for the major; #4958 makes it the exact pin, so one guard holds every copy)."""
    workflow = yaml.safe_load(_DOCS_CI.read_text(encoding="utf-8"))
    runs = "\n".join(str(step.get("run", ""))
                     for job in (workflow.get("jobs") or {}).values()
                     for step in job.get("steps") or [])
    ver = _one(r"""^\s*PROMTOOL_VERSION=["']?([^\s"'#]+)""", runs, "docs-ci PROMTOOL_VERSION")
    sha = _one(r"^\s*PROMTOOL_SHA256=([0-9a-f]{64})", runs, "docs-ci PROMTOOL_SHA256")
    assert (ver, sha) == (_ci_version(), _ci_sha()), (
        f"docs-ci.yaml pins promtool {ver} ({sha[:12]}…) but ci.yml pins "
        f"{_ci_version()} ({_ci_sha()[:12]}…). Run `make renovate-fixup`.")


def test_ci_promtool_cache_key_carries_no_version() -> None:
    """A version written into the cache key is one more copy to bump by hand,
    and a hit on a stale key is never re-saved. The key is the hash of the
    deployment manifest: the promtool pin cannot move without it (the test above)."""
    keys = {}
    for wf in (_CI_YML, _NIGHTLY_VM_REPLAY):
        workflow = yaml.safe_load(wf.read_text(encoding="utf-8"))
        keys[wf.name] = [step["with"]["key"]
                         for job in workflow["jobs"].values() for step in job.get("steps") or []
                         if step.get("name") == "Cache pinned binary downloads (promtool)"]
    # One shared key: nightly-vm-replay restores the entry ci.yml's runs saved.
    assert keys["ci.yml"] and keys["ci.yml"] == keys["nightly-vm-replay.yaml"], keys
    (key,) = set(keys["ci.yml"])
    assert f"hashFiles('{_PROM_DEPLOYMENT_REL}')" in key, key
    assert not re.search(r"\d+\.\d+\.\d+", key), key


def test_promtool_version_pin_matches_ci() -> None:
    """Dockerfile ARG PROM_VERSION must equal ci.yml's PROM_VERSION."""
    df = _DOCKERFILE.read_text(encoding="utf-8")
    ci = _CI_YML.read_text(encoding="utf-8")

    # Capture the bare version token, tolerant of optional surrounding quotes and
    # a trailing comment/whitespace ([^\s"'#]+ stops at the first of those), so a
    # cosmetic `="2.53.2"` or `=2.53.2  # note` on either side does NOT produce a
    # false skew (or a 0-match crash). Both sides go through the SAME extraction,
    # so equal versions compare equal regardless of quoting style.
    df_ver = _one(r"""^ARG PROM_VERSION=["']?([^\s"'#]+)""", df, "Dockerfile PROM_VERSION")
    ci_ver = _one(r"""^\s*PROM_VERSION=["']?([^\s"'#]+)""", ci, "ci.yml PROM_VERSION")

    assert df_ver == ci_ver, (
        f"promtool VERSION skew: recipe-preview Dockerfile pins {df_ver!r} but "
        f"ci.yml pins {ci_ver!r}. The verdict format is version-bound — bump BOTH "
        f"together (and refresh the per-arch SHA-256 digests)."
    )


def test_promtool_amd64_digest_matches_ci() -> None:
    """Dockerfile amd64 digest must equal ci.yml's (same artifact, same integrity)."""
    df = _DOCKERFILE.read_text(encoding="utf-8")
    ci = _CI_YML.read_text(encoding="utf-8")

    df_sha = _one(r"^ARG PROM_SHA256_amd64=([0-9a-f]{64})", df,
                  "Dockerfile PROM_SHA256_amd64")
    ci_sha = _one(r"^\s*PROM_SHA256=([0-9a-f]{64})", ci, "ci.yml PROM_SHA256")

    assert df_sha == ci_sha, (
        f"promtool amd64 SHA-256 skew: Dockerfile pins {df_sha} but ci.yml pins "
        f"{ci_sha}. Both download the same prometheus-<ver>.linux-amd64 tarball — "
        f"the digests MUST match."
    )


def test_devcontainer_promtool_pin_matches_ci() -> None:
    """Dev-container install script must pin the SAME promtool version+digest as ci.yml.

    Root cause #1134: a hand-installed dev-container promtool 2.53.2 diverged from the
    CI pin 3.x — Prometheus 3.0's left-open lookback flips boundary-sample semantics, so
    fixtures verified locally against 2.x failed the pinned CI promtool. The dev-container
    install is now codified (.devcontainer/install-promtool.sh) and this guard keeps it
    from silently drifting off the CI pin again.
    """
    assert _DEVCONTAINER_SH.is_file(), f"missing {_DEVCONTAINER_SH}"
    dc = _DEVCONTAINER_SH.read_text(encoding="utf-8")
    ci = _CI_YML.read_text(encoding="utf-8")

    dc_ver = _one(r"""^PROM_VERSION=["']?([^\s"'#]+)""", dc,
                  "install-promtool.sh PROM_VERSION")
    ci_ver = _one(r"""^\s*PROM_VERSION=["']?([^\s"'#]+)""", ci, "ci.yml PROM_VERSION")
    assert dc_ver == ci_ver, (
        f"promtool VERSION skew: .devcontainer/install-promtool.sh pins {dc_ver!r} but "
        f"ci.yml pins {ci_ver!r}. Lookback/verdict semantics are version-bound — bump "
        f"BOTH together (and refresh the SHA-256)."
    )

    dc_sha = _one(r"^PROM_SHA256=([0-9a-f]{64})", dc, "install-promtool.sh PROM_SHA256")
    ci_sha = _one(r"^\s*PROM_SHA256=([0-9a-f]{64})", ci, "ci.yml PROM_SHA256")
    assert dc_sha == ci_sha, (
        f"promtool amd64 SHA-256 skew: install-promtool.sh pins {dc_sha} but ci.yml "
        f"pins {ci_sha}. Both download the same prometheus-<ver>.linux-amd64 tarball — "
        f"the digests MUST match."
    )


def test_nightly_vm_replay_promtool_pin_matches_ci() -> None:
    """The nightly VM-replay leg installs its own promtool; it must be the CI pin."""
    nv = _NIGHTLY_VM_REPLAY.read_text(encoding="utf-8")
    ci = _CI_YML.read_text(encoding="utf-8")

    nv_ver = _one(r"""^\s*PROM_VERSION=["']?([^\s"'#]+)""", nv,
                  "nightly-vm-replay.yaml PROM_VERSION")
    ci_ver = _one(r"""^\s*PROM_VERSION=["']?([^\s"'#]+)""", ci, "ci.yml PROM_VERSION")
    assert nv_ver == ci_ver, (
        f"promtool VERSION skew: nightly-vm-replay.yaml pins {nv_ver!r} but ci.yml "
        f"pins {ci_ver!r}. Bump BOTH together (and refresh the SHA-256)."
    )

    nv_sha = _one(r"^\s*PROM_SHA256=([0-9a-f]{64})", nv, "nightly-vm-replay.yaml PROM_SHA256")
    ci_sha = _one(r"^\s*PROM_SHA256=([0-9a-f]{64})", ci, "ci.yml PROM_SHA256")
    assert nv_sha == ci_sha, (
        f"promtool amd64 SHA-256 skew: nightly-vm-replay.yaml pins {nv_sha} but "
        f"ci.yml pins {ci_sha}. Both download the same prometheus-<ver>.linux-amd64 "
        f"tarball — the digests MUST match."
    )


def test_dockerfile_pins_arm64_digest() -> None:
    """Multi-arch: the arm64 digest must also be pinned (no unverified download)."""
    df = _DOCKERFILE.read_text(encoding="utf-8")
    arm = _one(r"^ARG PROM_SHA256_arm64=([0-9a-f]{64})", df,
               "Dockerfile PROM_SHA256_arm64")
    assert len(arm) == 64


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
