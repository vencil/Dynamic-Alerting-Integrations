"""Vector pin gate — the version that VALIDATES the VRL must be the version
that RUNS it (#1293 follow-up).

"Which Vector" is answered in two places that no file layout can merge:

  * ``toolchain/vector.env`` — the CLI ci.yml (Python Tests) and the dev
    container install (#5052), and `vector test` over
    ``helm/vector/tests/projection_tests.yaml`` is the only place the shipped
    VRL is EXECUTED rather than string-matched. That nothing else keeps a copy
    of its version or checksum is
    ``tests/shared/test_toolchain_single_source.py``'s business.
  * ``helm/vector`` DEPLOYS an image (``values.yaml`` ``image.tag``, restated by
    ``Chart.yaml`` ``appVersion``, the chart README and the nightly scan matrix).

VRL is a versioned language — 0.55 rejects error-coalescing on infallible calls
that earlier releases accepted, and the chart's own VRL carries comments about
that — so a gate running a DIFFERENT vector than production can green-light
syntax or semantics the deployed binary will not honour. The drift was real
before this gate: the CLI was pinned to 0.55.0 while the chart shipped 0.57.0,
and both ``Chart.yaml`` appVersion and the chart README still claimed 0.55.0.

Pure file parsing — no vector, no helm, no network — so it runs in the standard
Python Tests job rather than only on binary-gated runs.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

import _lib_toolchain  # noqa: E402  (scripts/tools on sys.path: conftest)

_REPO = Path(__file__).resolve().parents[2]
_CI_YML = _REPO / ".github" / "workflows" / "ci.yml"
_VALUES = _REPO / "helm" / "vector" / "values.yaml"
_CHART = _REPO / "helm" / "vector" / "Chart.yaml"
_README = _REPO / "helm" / "vector" / "README.md"
_NIGHTLY = _REPO / ".github" / "workflows" / "nightly-image-scan.yaml"


def _one(pattern: str, text: str, what: str) -> str:
    """Return the single capture group for `pattern`, asserting exactly one match."""
    matches = re.findall(pattern, text, re.MULTILINE)
    assert len(matches) == 1, (
        f"expected exactly one {what} match for /{pattern}/, found {len(matches)}: {matches}"
    )
    return matches[0]


def _ci_version() -> str:
    """The pinned Vector release (toolchain/vector.env)."""
    return _lib_toolchain.get("vector", "VECTOR_VERSION")


def test_files_exist() -> None:
    for p in (_CI_YML, _VALUES, _CHART, _README, _NIGHTLY):
        assert p.is_file(), f"missing {p}"


def test_ci_installs_vector_from_the_pin() -> None:
    """The CI that runs `vector test` installs toolchain/vector.env's vector
    through the shared action (sha256 and `vector --version` checked)."""
    doc = yaml.safe_load(_CI_YML.read_text(encoding="utf-8"))
    installs = [step for job in doc["jobs"].values() for step in job.get("steps") or []
                if step.get("uses") == "./.github/actions/install-tool"
                and (step.get("with") or {}).get("tool") == "vector"]
    assert installs, "ci.yml no longer installs vector through ./.github/actions/install-tool"


def test_ci_pin_matches_the_deployed_image_tag() -> None:
    """⛔ The load-bearing one: the CLI that validates the VRL must be the version
    the chart actually deploys.

    ``image.tag`` carries a variant suffix (``-distroless-libc``); only the numeric
    release is comparable, so the suffix is stripped rather than matched.

    ⛔ Read via ``yaml.safe_load``, NOT a ``^\\s*tag:`` regex: values.yaml holds a
    SECOND ``tag:`` key (the log-projection sidecar's tenant-api image), so a text match here
    is ambiguous and would silently compare the wrong one. Structured file →
    parse the structure.
    """
    values = yaml.safe_load(_VALUES.read_text(encoding="utf-8"))
    tag = values["image"]["tag"]
    m = re.match(r"^(\d+\.\d+\.\d+)", tag)
    assert m, (
        f"values.yaml image.tag {tag!r} does not start with a semver release — this "
        f"gate cannot compare it to the CI pin. Keep the tag in <version>[-variant] form."
    )
    assert m.group(1) == _ci_version(), (
        f"vector RUNTIME skew: the chart deploys {tag!r} but CI validates the VRL with "
        f"{_ci_version()!r} (toolchain/vector.env). `vector test` would then prove "
        f"nothing about the binary that actually runs the shipped VRL. Set VECTOR_VERSION "
        f"to the image's release and run `make toolchain-fixup TOOLS=vector` (or move the "
        f"image back) — and remember image.digest in values.yaml is AUTHORITATIVE over the tag."
    )


def test_nightly_scan_ref_matches_the_chart_image() -> None:
    """The nightly CVE scan must scan the image the chart actually deploys.

    ``nightly-image-scan.yaml`` hand-copies the full pinned ref (repository, tag
    AND digest) into its matrix, annotated ``# helm/vector/values.yaml``. Nothing
    bound the two: ``image-ref-resolve.yaml`` verifies the values.yaml refs
    RESOLVE in the registry but never compares them to the matrix, and its own
    header comment (lines 6-8) names ``matrix↔values drift`` as a gap that
    "slips past" the nightly scan. So a digest bumped in one file and not the
    other would leave the chart deploying image A while CVE scanning image B —
    and, because ``image.digest`` is AUTHORITATIVE over the tag at deploy time,
    that also lets the deployed binary drift away from the version every other
    pin in this file agrees on, without any of them going red.

    Binding repository+tag+digest is checkable offline; "does this digest really
    belong to release X" is not (it needs a registry round-trip), so this gate
    deliberately proves consistency between the two in-repo copies rather than
    provenance of the digest itself.

    ⚠️ Scope: vector only. The same matrix↔values drift exists for every other
    entry in that scan (victoria-logs, envoy, …) — a repo-wide version of this
    check is tracked as #1302.
    """
    values = yaml.safe_load(_VALUES.read_text(encoding="utf-8"))
    image = values["image"]
    nightly = _NIGHTLY.read_text(encoding="utf-8")

    ref = _one(r"""^\s*ref:\s*["'](timberio/vector:[^"']+)["']""", nightly,
               "nightly-image-scan vector matrix ref")
    expected = f"{image['repository']}:{image['tag']}"
    digest = image.get("digest")
    if digest:
        expected = f"{expected}@{digest}"

    assert ref == expected, (
        f"nightly-image-scan.yaml scans {ref!r} but helm/vector/values.yaml deploys "
        f"{expected!r}. The scan matrix is a hand-copy of that file (its own comment "
        f"says so) — a drift means the CVE scan covers an image the cluster never "
        f"runs. Update both together."
    )


def test_chart_appversion_matches_the_deployed_image_tag() -> None:
    """Chart.yaml appVersion restates the deployed Vector release; it drifted to a
    stale 0.55.0 while the image shipped 0.57.0, so pin it."""
    app = _one(r"""^appVersion:\s*["']?([^\s"'#]+)""", _CHART.read_text(encoding="utf-8"),
               "Chart.yaml appVersion")
    assert app == _ci_version(), (
        f"Chart.yaml appVersion is {app!r} but the pinned Vector release is "
        f"{_ci_version()!r}. appVersion documents the app being deployed — a stale "
        f"value misleads anyone reading the chart for the runtime version."
    )


def test_chart_readme_image_ref_matches() -> None:
    """The chart README states the image reference in prose; it drifted too."""
    ref = _one(r"timberio/vector:([^\s`'\"]+)", _README.read_text(encoding="utf-8"),
               "README timberio/vector image ref")
    m = re.match(r"^(\d+\.\d+\.\d+)", ref)
    assert m and m.group(1) == _ci_version(), (
        f"chart README names timberio/vector:{ref} but the pinned Vector release is "
        f"{_ci_version()!r}. Prose copies of a version drift silently — update it."
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
