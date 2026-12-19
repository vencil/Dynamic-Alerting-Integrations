"""The one Trivy scan filter every CI scan of our images uses (#3870).

Three scans of our images: the release gate (release_publish.py image, hard,
exit code 1), nightly-image-scan.yaml (trivy-action, capture, `exit-code: 0`)
and component-docker-build.yaml (trivy-action, PR-time, informational). They
differ in whether a finding fails the run; they must NOT differ in what counts
as a finding, or the nightly early warning and the PR-time output stop
predicting what will block a release.

So the filter is defined once, where it decides something — SCAN_FILTER in
scripts/tools/dx/release_publish.py, whose `image` subcommand runs the release
scan itself since #3898 (every platform of the candidate, by its own digest) —
and re-exported here for each guard of the trivy-action consumers:
  - tests/ops/test_release_scan_before_publish.py
  - tests/ops/test_nightly_scan_matrix_drift.py
  - tests/shared/test_trivy_scan_contract.py (asserts every trivy-action step
    in every workflow carries it).

⛔ `ignore-unfixed: true` is a stance, not a default: the release gate blocks
on what a rebuild or a bump can fix. A finding with no fixed version is the
nightly scan's job (it reports with the same filter, so an unfixed finding
never blocks a release and is never silently dropped either — it surfaces
there once a fix ships). Turning it off would make every upstream-unfixed CVE
stop every release with no lever to clear it. Change it in release_publish.py
or not at all: the three consumers move together.

Not in this module, on purpose: `exit-code` (it is the one thing the three
consumers legitimately differ on) and `trivyignores` (scoped per image; see
each guard).

⛔ The dependency-manifest scan (scripts/tools/dx/scan_dep_manifests.py,
#5009) shares SCAN_FILTER in its PR gate ONLY. Its nightly report counts
every severity (NIGHTLY_FILTER), by ruling: a LOW in a toolchain pin is worth
a line in the tracking issue but not a red PR. The gate is held to SCAN_FILTER
by tests/dx/test_scan_dep_manifests.py, and no workflow may run a trivy scan
outside these scripts (tests/shared/test_trivy_scan_contract.py).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

_PUBLISH = Path(__file__).resolve().parents[1] / "scripts" / "tools" / "dx" / "release_publish.py"


def _release_filter() -> dict[str, object]:
    spec = importlib.util.spec_from_file_location("_release_publish_scan_filter", _PUBLISH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return dict(module.SCAN_FILTER)


#: What counts as a finding. `severity` filters AT SCAN TIME — a HIGH dropped
#: here never reaches any downstream report — so it is pinned exactly, not
#: "contains CRITICAL". The release gate's own value, not a copy of it.
SCAN_FILTER: dict[str, object] = _release_filter()

#: trivy-action inputs that say WHAT to scan and WHERE the answer goes. They
#: cannot shrink what Trivy looks for. `version` picks the binary and is pinned
#: by tests/shared/test_toolchain_pin_parity.py. One value of `format` is NOT
#: neutral — see SARIF_FORMAT.
NEUTRAL_KEYS = frozenset({"image-ref", "format", "output", "version"})

#: trivy-action v0.36.0 entrypoint.sh: `format: sarif` without
#: `limit-severities-for-sarif: true` runs `unset TRIVY_SEVERITY`, so the
#: pinned severity silently stops applying to that consumer.
SARIF_FORMAT = "sarif"


def filter_mismatches(with_: dict) -> list[str]:
    """Each way a trivy-action `with:` stops applying SCAN_FILTER."""
    problems = [
        f"{key}={with_.get(key)!r} (expected {want!r})"
        for key, want in SCAN_FILTER.items()
        # str(): YAML `true` loads as True; a quoted "true" is a different
        # literal and is refused rather than guessed at.
        if key not in with_ or str(with_[key]) != str(want)
    ]
    if str(with_.get("format", "")).strip().lower() == SARIF_FORMAT:
        problems.append(
            f"format={with_['format']!r} — trivy-action unsets the severity filter for sarif"
        )
    return problems
