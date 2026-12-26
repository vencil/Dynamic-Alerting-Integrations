"""The BYO Prometheus floor has one source, and the docs and CI follow it (#4929).

`toolchain/prometheus-floor.env` holds the oldest Prometheus a
bring-your-own Prometheus may run. Two things hang off it:

- the docs' "Prometheus ≥ X.Y" prerequisite, which used to be hand-written in
  six places with nothing checking it (it said 2.41 while a rule pack already
  needed 2.42's `keep_firing_for`);
- ci.yml's `Lint Rule Packs` job, which runs that version's
  `promtool check rules` over every rule pack
  (scripts/ops/check_rulepacks_prometheus_floor.sh).

This file holds both to the constant. It reads files only: the promtool run
itself is the CI step.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "tests"))
from _tree import repo_files  # noqa: E402
_FLOOR_ENV = _REPO / "toolchain" / "prometheus-floor.env"
_CHECK_SCRIPT = _REPO / "scripts" / "ops" / "check_rulepacks_prometheus_floor.sh"
_CI_YML = _REPO / ".github" / "workflows" / "ci.yml"
_TOOLCHAIN_DOC = _REPO / "docs" / "internal" / "toolchain-versions.md"

# The pages that state the prerequisite today. Each must keep stating it:
# dropping the sentence would leave BYO users without the floor.
_DOCS_STATING_THE_FLOOR = (
    "docs/integration/byo-prometheus-integration.md",
    "docs/integration/byo-prometheus-integration.en.md",
    "docs/integration/federation-integration.md",
    "docs/integration/federation-integration.en.md",
    "docs/integration/prometheus-operator-integration.md",
    "docs/integration/prometheus-operator-integration.en.md",
)

# "Prometheus ≥ 2.42", "Prometheus 需 ≥ 2.42", "Prometheus >= v2.42".
# "Prometheus Operator ≥ 0.65.0" is another product's floor and does not match:
# only whitespace or 需 may stand between the name and the sign.
_FLOOR_CLAIM = re.compile(r"Prometheus\s*(?:需\s*)?(?:≥|>=)\s*v?(\d+)\.(\d+)")


def _floor() -> tuple[str, str]:
    values = {}
    for line in _FLOOR_ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        key, sep, value = line.partition("=")
        assert sep, f"{_FLOOR_ENV.name}: not KEY=VALUE: {line!r}"
        values[key.strip()] = value.strip()
    assert set(values) == {"PROMETHEUS_FLOOR_VERSION", "PROMETHEUS_FLOOR_SHA256"}, values
    return values["PROMETHEUS_FLOOR_VERSION"], values["PROMETHEUS_FLOOR_SHA256"]


def test_the_floor_is_an_exact_version_with_a_digest():
    version, sha = _floor()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), version
    assert re.fullmatch(r"[0-9a-f]{64}", sha), sha


def _claims(text: str) -> list[str]:
    return [f"{m.group(1)}.{m.group(2)}" for m in _FLOOR_CLAIM.finditer(text)]


def test_the_claim_pattern_reads_the_forms_the_docs_use():
    assert _claims("Prometheus ≥ 2.42 (x)") == ["2.42"]
    assert _claims("Prometheus 需 ≥ 2.42（x）") == ["2.42"]
    assert _claims("Prometheus >= v3.1.0") == ["3.1"]
    assert _claims("Prometheus Operator ≥ 0.65.0") == []


def test_every_doc_claim_names_the_floor():
    version, _ = _floor()
    want = ".".join(version.split(".")[:2])
    wrong = []
    # repo_files: tracked or untracked-not-ignored, so an ignored local draft
    # under docs/ cannot turn this red.
    docs = _REPO / "docs"
    for path in sorted(p for p in repo_files(".md") if docs in p.parents):
        for got in _claims(path.read_text(encoding="utf-8")):
            if got != want:
                wrong.append(f"{path.relative_to(_REPO)}: Prometheus ≥ {got}")
    assert not wrong, (
        f"toolchain/prometheus-floor.env says the BYO floor is {version}; "
        f"these docs say otherwise: {wrong}"
    )


def test_the_pages_that_state_the_floor_still_state_it():
    missing = [p for p in _DOCS_STATING_THE_FLOOR
               if not _claims((_REPO / p).read_text(encoding="utf-8"))]
    assert not missing, f"no 'Prometheus ≥ X.Y' prerequisite left in: {missing}"


def test_the_check_reads_the_floor_instead_of_writing_its_own():
    version, sha = _floor()
    script = _CHECK_SCRIPT.read_text(encoding="utf-8")
    assert ". toolchain/prometheus-floor.env" in script
    assert version not in script and sha not in script, (
        "the check script spells the floor itself; it must only read "
        "toolchain/prometheus-floor.env"
    )
    # Which files are rule packs comes from the one declaration (#4929 review).
    assert "cr.source_and_example_packs(" in script


def test_ci_runs_the_check_in_lint_rule_packs_with_a_cache_keyed_on_the_floor():
    ci = yaml.safe_load(_CI_YML.read_text(encoding="utf-8"))
    steps = ci["jobs"]["lint-rule-packs"]["steps"]
    runs = [s for s in steps
            if "scripts/ops/check_rulepacks_prometheus_floor.sh" in str(s.get("run", ""))]
    assert len(runs) == 1, "Lint Rule Packs must run check_rulepacks_prometheus_floor.sh once"
    assert "continue-on-error" not in runs[0], "the floor check must fail the job"
    caches = [s for s in steps
              if str(s.get("uses", "")).startswith("actions/cache@")
              and "prometheus-floor.env" in str(s.get("with", {}).get("key", ""))]
    assert len(caches) == 1, "expected one actions/cache step keyed on prometheus-floor.env"
    assert caches[0]["with"]["path"] == "~/.cache/vibe-dl-prometheus-floor"
    # The script's default download dir must be the cached path, or the cache
    # saves an empty dir and every run downloads again.
    assert "${VIBE_DL_DIR:-$HOME/.cache/vibe-dl-prometheus-floor}" in _CHECK_SCRIPT.read_text(
        encoding="utf-8")
    assert steps.index(caches[0]) < steps.index(runs[0])


def test_the_toolchain_table_names_the_floor_source():
    assert "toolchain/prometheus-floor.env" in _TOOLCHAIN_DOC.read_text(encoding="utf-8")
