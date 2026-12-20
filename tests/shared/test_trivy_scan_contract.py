"""Every Trivy scan in CI uses the same finding filter (#3870).

The release gate blocks on findings, nightly-image-scan.yaml reports them,
component-docker-build.yaml shows them on the PR. Those three only predict
each other if they agree on what a finding IS — `severity` and
`ignore-unfixed`. Since #3898 the release scan runs inside
scripts/tools/dx/release_publish.py, which defines SCAN_FILTER and passes it as
trivy flags (tested in tests/dx/test_release_publish.py); tests/_trivy_contract.py
re-exports it, and this test holds every trivy-action step to it. Before this
test the PR-time workflow said "same severity/ignore-unfixed contract as
release.yaml" in a comment and nothing checked it.

Discovery is by parsing every workflow and every step that `uses:`
aquasecurity/trivy-action, so a new scan anywhere joins the contract without
being listed. A workflow that fails to parse is a failure, not a skip.

The trivy CLI is the other way in, and it is held to the same single source
from the other side: no workflow `run:` invokes a trivy scan subcommand
itself. A CLI scan goes through a script that takes its filter from Python —
release_publish.py (SCAN_FILTER) or scan_dep_manifests.py (#5009: SCAN_FILTER
for its PR gate, its own NIGHTLY_FILTER of every severity for the nightly
report, by ruling) — so the flags are never retyped in shell.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest
import yaml

from _trivy_contract import SCAN_FILTER, filter_mismatches

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = ROOT / ".github" / "workflows"
_TRIVY_ACTION = "aquasecurity/trivy-action"


def _workflows() -> dict[str, dict]:
    return {
        p.name: yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        for p in sorted(WORKFLOWS_DIR.glob("*.y*ml"))
    }


def trivy_steps(workflows: dict[str, dict]) -> list[tuple[str, dict]]:
    found = []
    for wf_name, wf in workflows.items():
        for job_name, job in (wf.get("jobs") or {}).items():
            for step in (job or {}).get("steps") or []:
                if str(step.get("uses") or "").startswith(_TRIVY_ACTION):
                    found.append((f"{wf_name}::{job_name}", step))
    return found


#: The trivy-action consumers this contract exists for. Spelled out, not
#: counted: a floor derived from what is found shrinks with it. release.yaml is
#: not one since #3898 (its scan is release_publish.py's).
CONSUMERS = ("nightly-image-scan.yaml", "component-docker-build.yaml")


def check(workflows: dict[str, dict]) -> list[str]:
    steps = trivy_steps(workflows)
    found = {where.split("::")[0] for where, _ in steps}
    missing = [w for w in CONSUMERS if w not in found]
    if missing:
        return [f"no Trivy step found in {missing} ({[w for w, _ in steps]}) — discovery drifted"]
    return [
        f"{where}: {m}"
        for where, step in steps
        for m in filter_mismatches(step.get("with") or {})
    ]


def test_every_trivy_scan_shares_the_finding_filter() -> None:
    problems = check(_workflows())
    assert not problems, (
        "these Trivy steps disagree with tests/_trivy_contract.py SCAN_FILTER "
        f"{SCAN_FILTER}:\n  " + "\n  ".join(problems)
    )


@pytest.mark.parametrize("workflow", [
    "nightly-image-scan.yaml", "component-docker-build.yaml",
])
@pytest.mark.parametrize("key,value", [
    ("severity", "CRITICAL"), ("ignore-unfixed", False), ("format", "sarif"), ("format", "SARIF"),
])
def test_a_drifted_consumer_is_named(workflow: str, key: str, value) -> None:
    wfs = copy.deepcopy(_workflows())
    where, step = next((w, s) for w, s in trivy_steps({workflow: wfs[workflow]}))
    step["with"][key] = value
    problems = check(wfs)
    assert any(p.startswith(f"{where}: {key}=") for p in problems), problems


def test_a_consumer_that_loses_its_trivy_step_is_named() -> None:
    wfs = copy.deepcopy(_workflows())
    for job in wfs["component-docker-build.yaml"]["jobs"].values():
        job["steps"] = [st for st in (job or {}).get("steps") or []
                        if not str(st.get("uses") or "").startswith(_TRIVY_ACTION)]
    problems = check(wfs)
    assert problems and "component-docker-build.yaml" in problems[0], problems


#: Trivy's scan subcommands (aliases included).
_TRIVY_SCANS = frozenset({"fs", "filesystem", "image", "i", "rootfs", "repo", "repository",
                          "sbom", "config", "k8s", "vm"})
#: Words that may stand before a command in the same position.
_PREFIX_WORDS = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!",
                           "sudo", "env", "exec", "time", "command"})
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def _is_trivy_scan(line: str) -> bool:
    """A trivy SCAN in command position: after a separator, `(` or `$(`, a
    shell keyword, `sudo` / `env` / `exec` or VAR=value prefixes, optionally
    through a path; global flags may sit before the subcommand, with or
    without a value. Walked token by token rather than one regex: the regex
    form backtracked exponentially (CodeQL, #5016). `trivy --version` and
    the installer are not scans."""
    for segment in re.split(r"[;&|(]|\$\(", line):
        words = segment.split()
        i = 0
        while i < len(words) and (words[i] in _PREFIX_WORDS or _ASSIGNMENT.match(words[i])):
            i += 1
        if i >= len(words) or words[i].rsplit("/", 1)[-1] != "trivy":
            continue
        i += 1
        while i < len(words) and words[i].startswith("-"):
            takes_value = ("=" not in words[i] and i + 1 < len(words)
                           and not words[i + 1].startswith("-")
                           and words[i + 1] not in _TRIVY_SCANS)
            i += 2 if takes_value else 1
        if i < len(words) and words[i] in _TRIVY_SCANS:
            return True
    return False


def _run_lines(run: str) -> list[str]:
    joined = re.sub(r"\\\n\s*", " ", run)
    return [ln.strip() for ln in joined.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def test_the_command_matcher_sees_a_scan_and_only_a_scan() -> None:
    for scan in ("trivy fs --severity LOW .", "/usr/local/bin/trivy image x",
                 "set -e; trivy --quiet fs .", "out=$(trivy fs .)", "trivy \\\n  fs .",
                 # found by review: a flag with a value, a keyword, sudo, an env prefix
                 "trivy --cache-dir /tmp/c fs --severity LOW .", "if trivy fs .; then",
                 "sudo trivy image x", "TRIVY_SEVERITY=LOW trivy fs .",
                 "trivy --cache-dir=/tmp/c image x"):
        assert any(_is_trivy_scan(ln) for ln in _run_lines(scan)), scan
    for other in ("trivy --version", "bash scripts/ops/install_tool.sh trivy",
                  "echo trivy-fs-report", "# trivy fs .", "python3 scan_dep_manifests.py"):
        assert not any(_is_trivy_scan(ln) for ln in _run_lines(other)), other


def test_no_workflow_runs_a_trivy_scan_itself() -> None:
    hits = []
    runs = 0
    for wf_name, wf in _workflows().items():
        for job_name, job in (wf.get("jobs") or {}).items():
            for step in (job or {}).get("steps") or []:
                run = step.get("run")
                if not isinstance(run, str):
                    continue
                runs += 1
                hits += [f"{wf_name}::{job_name}: {ln[:120]}" for ln in _run_lines(run)
                         if _is_trivy_scan(ln)]
    assert runs > 100, f"anti-vacuity: only {runs} run: steps parsed"
    assert not hits, (
        "a workflow runs trivy directly, with its filter flags typed in shell where "
        "no contract sees them:\n  " + "\n  ".join(hits) + "\nScan through "
        "release_publish.py or scan_dep_manifests.py (or trivy-action, held above).")
