"""Release scan-before-publish ordering guard (#1278, #3870, #3898).

`release.yaml` used to build and push every component image straight to its
formal tags, push the Helm chart, and only THEN run the Trivy hard gate. Then
(#3898) the gate was a trivy-action step given the candidate INDEX digest, and
Trivy given an index scans one platform — the runner's, amd64 — so arm64 was
published unscanned while this guard was green: it checked that the scanned
digest was the published one, and it was; what was scanned behind it was not.

Since #3898 the scan runs INSIDE the image publish
(scripts/tools/dx/release_publish.py image): it expands the candidate index
and scans every platform by its own digest, before it signs or writes a tag,
with nothing in
the workflow able to configure it (no TRIVY_* reaches trivy, it runs in an
empty directory, the version is the pinned one, the waiver register is the
image's own). Those properties are the tool's and are tested on the tool,
tests/dx/test_release_publish.py — with mutations. What is left for the
workflow is ORDER, which this guard parses from the YAML (not a grep over its
text): for every job that pushes an image with `docker/build-push-action`,

  1. the build step pushes ONLY candidate tags (`:candidate-…`), never a
     formal one — nothing a customer pulls exists before the scan;
  2. the job has exactly one image publish step (`release_publish.py image`),
     and its DIGEST is the build step's own digest
     (`${{ steps.<build>.outputs.digest }}`), so the scanned object IS the
     built one;
  3. every other publishing step — `helm push` (`release_publish.py chart`),
     `cosign sign-blob`, `syft` SBOM generation, the Release upload
     (`release_publish.py assets`) — sits AFTER the image publish, so a
     failed scan withholds them too;
  4. no step after the image publish has an `if:` calling a status function
     (`always()` / `failure()` / `cancelled()` / `success()`, any case) —
     such a step drops the implicit `success() &&` and runs after a failed
     scan. Publish steps cannot carry `if:` or `continue-on-error` at all, nor
     can their jobs (test_release_immutable_wiring.py);
  5. the repo tracks neither `trivy.yaml` nor `trivy-secret.yaml` at its
     root. The release scan cannot read them (empty working directory), but
     the nightly and PR-time trivy-action scans run in the checkout and would
     (`--config` / `--secret-config` default to these names in v0.74.0),
     and those scans must keep predicting the release gate.

What a waiver file may contain is governed in ONE place for every workflow:
test_every_waiver_entry_has_expiry_and_justification in
tests/ops/test_nightly_scan_matrix_drift.py.

⛔ Threat model, as in test_release_immutable_wiring.py: this catches honest
mistakes and structural drift, not deliberate obfuscation.

Vacuity: a guard that finds no publishing job passes while covering nothing,
so the discovered job set and the per-kind publish-step counts are asserted
non-empty.
"""
from __future__ import annotations

import re
from pathlib import Path

import copy
import subprocess

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "release.yaml"

_BUILD_ACTION = "docker/build-push-action"
_IMAGE_PUBLISH = re.compile(r"\brelease_publish\.py\s+image\b")

# Kinds of publishing step, keyed by how the step does it. Matched against the
# `run:` script of a step (shell commands), never against its name or comments.
# Since #3848 promotion, image signing, `helm push` and the Release upload run
# inside scripts/tools/dx/release_publish.py (the only publisher
# test_release_immutable_wiring.py allows), so its subcommands are what is
# matched here; the raw commands are kept so a step that bypassed the wrapper
# would still be ordered.
_PUBLISH_RUN_PATTERNS = {
    "promote": re.compile(r"\bimagetools\s+create\b|release_publish\.py\s+image\b"),
    "helm-push": re.compile(r"\bhelm\s+push\b|release_publish\.py\s+chart\b"),
    "cosign": re.compile(r"\bcosign\s+sign(-blob)?\b|release_publish\.py\s+assets\b"),
    "sbom": re.compile(r"\bsyft\s"),
    "gh-release": re.compile(r"\bgh\s+release\s+(create|upload)\b|release_publish\.py\s+assets\b"),
}


def _strip_comments(script: str) -> str:
    """Drop whole-line shell comments so a comment naming `helm push` is not a call."""
    return "\n".join(
        line for line in script.splitlines() if not line.lstrip().startswith("#")
    )


def _load(path: Path = WORKFLOW) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _uses(step: dict) -> str:
    return str(step.get("uses") or "")


def _publishing_jobs(doc: dict) -> dict:
    jobs = {}
    for name, job in (doc.get("jobs") or {}).items():
        steps = (job or {}).get("steps") or []
        if any(
            _uses(s).startswith(_BUILD_ACTION)
            and str((s.get("with") or {}).get("push")).lower() == "true"
            for s in steps
        ):
            jobs[name] = steps
    return jobs


def check_release_workflow(doc: dict) -> list[str]:
    """Return every violation of the scan-before-publish contract."""
    problems: list[str] = []
    jobs = _publishing_jobs(doc)
    if not jobs:
        return ["no job pushes an image with docker/build-push-action — guard would be vacuous"]

    seen_kinds: set[str] = set()
    for job_name, steps in jobs.items():
        where = f"release.yaml::{job_name}"

        builds = [
            (i, s) for i, s in enumerate(steps)
            if _uses(s).startswith(_BUILD_ACTION)
            and str((s.get("with") or {}).get("push")).lower() == "true"
        ]
        build_ids = set()
        for i, s in builds:
            sid = s.get("id")
            if not sid:
                problems.append(f"{where}: build step #{i} has no `id`, so nothing can name its digest")
                sid = f"#{i}"
            else:
                build_ids.add(sid)
            tags =[t.strip() for t in str((s.get("with") or {}).get("tags") or "").splitlines() if t.strip()]
            if not tags:
                problems.append(f"{where}: build step {sid!r} pushes with no tags")
            for tag in tags:
                if ":candidate-" not in tag:
                    problems.append(
                        f"{where}: build step {sid!r} pushes non-candidate tag {tag!r} "
                        "before the scan — a formal tag must only appear by promotion"
                    )

        publishes = [(i, s) for i, s in enumerate(steps)
                     if _IMAGE_PUBLISH.search(_strip_comments(str(s.get("run") or "")))]
        if len(publishes) != 1:
            problems.append(f"{where}: expected exactly one image publish step "
                            f"(release_publish.py image), found {len(publishes)}")
            continue
        pub_idx, pub = publishes[0]
        digest = str((pub.get("env") or {}).get("DIGEST") or "")
        named = re.fullmatch(r"\$\{\{\s*steps\.([\w-]+)\.outputs\.digest\s*\}\}", digest)
        if not named or named.group(1) not in build_ids:
            problems.append(
                f"{where}: the image publish step's DIGEST is {digest!r}, not "
                f"`${{{{ steps.<build>.outputs.digest }}}}` of this job's build step "
                f"{sorted(build_ids)} — what is scanned and promoted may differ from what was built"
            )
        if not re.search(r'--digest\s+"\$DIGEST"', _strip_comments(str(pub.get("run") or ""))):
            problems.append(f"{where}: the image publish step does not pass --digest \"$DIGEST\"")

        for i, s in enumerate(steps):
            if i == pub_idx:
                seen_kinds.add("promote")
                continue
            script = _strip_comments(str(s.get("run") or ""))
            if not script:
                continue
            for kind in (k for k, pat in _PUBLISH_RUN_PATTERNS.items() if pat.search(script)):
                seen_kinds.add(kind)
                if i < pub_idx:
                    problems.append(
                        f"{where}: {kind} step {s.get('name')!r} (#{i}) runs before the image "
                        f"publish (#{pub_idx}), which is where every platform is scanned"
                    )

    for kind in ("promote", "helm-push", "cosign", "sbom", "gh-release"):
        if kind not in seen_kinds:
            problems.append(f"no {kind} step found in any publishing job — pattern drifted, guard is vacuous for it")
    return problems


# ── nothing after the publish may run when it failed (#3870) ────────────────

#: Any status function opts the step out of the implicit `success() &&` — including
#: `success()` itself (`success() || inputs.force` runs after a failed scan).
#: GitHub matches function names case-insensitively.
_STATUS_FN = re.compile(r"\b(?:always|failure|cancelled|success)\s*\(", re.IGNORECASE)


def check_nothing_runs_past_a_failed_scan(doc: dict) -> list[str]:
    """Every step after the image publish (where the scan is) that would run after it failed."""
    problems: list[str] = []
    for job_name, steps in _publishing_jobs(doc).items():
        where = f"release.yaml::{job_name}"
        pub = [i for i, s in enumerate(steps)
               if _IMAGE_PUBLISH.search(_strip_comments(str(s.get("run") or "")))]
        if not pub:
            problems.append(f"{where}: no image publish step — nothing to order after")
            continue
        for i, s in enumerate(steps[pub[0] + 1:], start=pub[0] + 1):
            cond = s.get("if")
            if cond is not None and _STATUS_FN.search(str(cond)):
                problems.append(
                    f"{where}: step {s.get('name')!r} (#{i}) after the image publish has "
                    f"`if: {cond}` — it runs even when the scan failed"
                )
    return problems


#: Files Trivy v0.74.0 reads from its working directory with no flag (`trivy image
#: --help`: `--config` default "trivy.yaml", `--secret-config` default
#: "trivy-secret.yaml"). `.trivyignore` is the waiver test's (see module docstring).
ROOT_CONFIG_FILES = ("trivy.yaml", "trivy-secret.yaml")


def root_trivy_config_problems(root: Path = ROOT) -> list[str]:
    """A Trivy config file tracked at the repo root, which Trivy loads from its working directory."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", *ROOT_CONFIG_FILES],
        cwd=root, capture_output=True, encoding="utf-8", timeout=60,
    )
    assert out.returncode == 0, out.stderr
    return [
        f"{p} is tracked at the repo root — Trivy loads it by default and it can narrow the "
        "release scan (scanners, pkg types, skip dirs, disabled secret rules)"
        for p in out.stdout.split("\0") if p
    ]


def test_release_scans_before_it_publishes() -> None:
    problems = check_release_workflow(_load())
    assert not problems, "\n".join(problems)


def test_every_publishing_job_is_discovered() -> None:
    """The set of image-pushing jobs must equal the set of jobs that publish an image.

    A job that stops using build-push-action (e.g. switches to raw `docker
    buildx build --push`) would silently drop out of the guard above.
    """
    doc = _load()
    jobs_publishing = {
        name for name, job in doc["jobs"].items()
        if any(_IMAGE_PUBLISH.search(_strip_comments(str(s.get("run") or "")))
               for s in (job or {}).get("steps") or [])
    }
    assert jobs_publishing, "no release_publish.py image step in release.yaml at all"
    assert set(_publishing_jobs(doc)) == jobs_publishing


def _publish(doc: dict, job: str = "release-exporter") -> dict:
    return next(s for s in doc["jobs"][job]["steps"]
                if _IMAGE_PUBLISH.search(str(s.get("run") or "")))


def _move_before_publish(doc: dict, needle: str, job: str = "release-exporter") -> None:
    steps = doc["jobs"][job]["steps"]
    step = next(s for s in steps if needle in str(s.get("run") or ""))
    steps.remove(step)
    steps.insert(steps.index(_publish(doc, job)), step)


#: Each regression shape → a fragment of the message the rule that must catch it emits.
ORDER_MUTATIONS = {
    "formal-tag-at-build": (lambda d: next(
        s for s in d["jobs"]["release-exporter"]["steps"] if _uses(s).startswith(_BUILD_ACTION)
    )["with"].__setitem__("tags", "ghcr.io/vencil/threshold-exporter:latest\n"),
        "pushes non-candidate tag"),
    "chart-before-scan": (lambda d: _move_before_publish(d, "release_publish.py chart"),
                          "helm-push step"),
    "assets-before-scan": (lambda d: _move_before_publish(d, "release_publish.py assets",
                                                          "release-da-tools"), "gh-release step"),
    "publish-other-digest": (lambda d: _publish(d)["env"].__setitem__(
        "DIGEST", "${{ steps.other.outputs.digest }}"), "DIGEST is"),
    "publish-tag-digest": (lambda d: _publish(d)["env"].__setitem__(
        "DIGEST", "sha256:" + "0" * 64), "DIGEST is"),
    "publish-digest-not-passed": (lambda d: _publish(d).__setitem__(
        "run", _publish(d)["run"].replace('--digest "$DIGEST"', '--digest "sha256:0"')),
        'does not pass --digest'),
    "two-image-publishes": (lambda d: d["jobs"]["release-exporter"]["steps"].append(
        copy.deepcopy(_publish(d))), "expected exactly one image publish step"),
}


@pytest.mark.parametrize("bad", sorted(ORDER_MUTATIONS))
def test_guard_rejects_known_regressions(bad: str) -> None:
    """Each regression shape must be refused BY ITS OWN RULE, not by a neighbour."""
    mutate, expected = ORDER_MUTATIONS[bad]
    doc = copy.deepcopy(_load())
    mutate(doc)
    problems = check_release_workflow(doc)
    assert any(expected in p for p in problems), f"{bad}: no problem mentions {expected!r}: {problems}"


def test_nothing_runs_past_a_failed_scan() -> None:
    problems = check_nothing_runs_past_a_failed_scan(_load())
    assert not problems, "\n".join(problems)


def _after_publish(doc: dict, job: str = "release-exporter") -> dict:
    steps = doc["jobs"][job]["steps"]
    return next(s for s in steps if "release_publish.py chart" in str(s.get("run") or ""))


@pytest.mark.parametrize("cond", [
    "always()", "${{ !cancelled() }}", "failure()", "success() || inputs.force", "Always()",
])
def test_a_step_that_runs_after_a_failed_scan_is_refused(cond: str) -> None:
    doc = copy.deepcopy(_load())
    _after_publish(doc).update({"if": cond})
    problems = check_nothing_runs_past_a_failed_scan(doc)
    assert any("runs even when the scan failed" in p for p in problems), problems


def test_the_release_workflow_no_longer_carries_its_own_trivy_step() -> None:
    """The scan is the publish's (#3898). A trivy-action step back in release.yaml
    would be a second, amd64-only scan that reads as the gate and is not one."""
    steps = [s for job in _load()["jobs"].values() for s in (job or {}).get("steps") or []]
    assert not [s.get("name") for s in steps if _uses(s).startswith("aquasecurity/trivy-action")]


def test_no_trivy_config_file_at_the_repo_root() -> None:
    """Trivy reads `ROOT_CONFIG_FILES` from its working directory (the checkout root) by default.

    Either can narrow the release gate with no change to release.yaml at all.
    """
    problems = root_trivy_config_problems()
    assert not problems, "\n".join(problems)


# Spelled out, not `ROOT_CONFIG_FILES`: a case list derived from the constant
# under test shrinks with it, so dropping a name would drop its test too.
@pytest.mark.parametrize("name", ["trivy.yaml", "trivy-secret.yaml"])
def test_root_trivy_config_probe_sees_a_tracked_file(tmp_path: Path, name: str) -> None:
    """The probe must answer from git's index, so a tracked file is seen and an untracked one is not."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, timeout=60)
    (tmp_path / name).write_text("disable-rules: [github-pat]\n", encoding="utf-8")
    assert root_trivy_config_problems(tmp_path) == []
    subprocess.run(["git", "-C", str(tmp_path), "add", name], check=True, timeout=60)
    problems = root_trivy_config_problems(tmp_path)
    assert len(problems) == 1 and problems[0].startswith(f"{name} is tracked"), problems
