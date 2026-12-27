"""release.yaml: nothing is published before every gate, and by one job only (ADR-505).

What `publish` does with what it is handed is release_publish.py's, tested in
tests/dx/test_release_publish.py. This holds the workflow around it, parsed as
YAML (comments dropped):

  1. it starts by hand or weekly, never from a tag or a push;
  2. each job's `permissions:` are exactly the ones listed here. Only `publish`
     can write contents, sign (`id-token`) or run in the `release` environment;
  3. `publish` needs every other gate and its one publishing command is
     `release_publish.py publish`; no other step anywhere runs a publisher;
  4. the build job pushes candidate tags only, and an image's digest reaches
     the next job through `release_publish.py scan` alone, on the digest that
     was built (and, for da-tools, after its smoke test);
  5. images and charts are release_publish's IMAGES and CHARTS, and every job
     that builds something stamps the planned version first;
  6. no step or job can turn a failure into a pass.

It catches honest mistakes and drift, not obfuscation: whoever can edit
release.yaml can edit this file.
"""
from __future__ import annotations

import copy
import re
import subprocess
from pathlib import Path

import pytest

import release_publish as rp
from _workflow_steps import load_workflow

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "release.yaml"
VERSION = "${{ needs.plan.outputs.version }}"
CANDIDATE = ("${{ env.REGISTRY }}/${{ env.IMAGE_OWNER }}/${{ matrix.image }}"
             ":candidate-${{ github.run_id }}-${{ github.run_attempt }}")
BUILT = "${{ steps.build.outputs.digest }}"

#: job → its whole `permissions:` (None: the workflow's contents: read).
PERMISSIONS = {
    "plan": {"contents": "read", "actions": "read", "checks": "read", "packages": "read"},
    "build": {"contents": "read", "packages": "write"},
    "charts": None,
    "assets": {"contents": "read", "actions": "read", "packages": "read"},
    "install": None,
    "publish": {"contents": "write", "packages": "write", "id-token": "write"},
    "announce": {"actions": "write"},
    "report-failure": {"contents": "read", "issues": "write"},
}
#: job → the only `if:` it may have.
CONDITIONS = {
    "publish": "needs.plan.outputs.rehearsal == 'false'",
    "report-failure": "github.event_name == 'schedule' && !cancelled() && (contains(needs.*.result, "
                      "'failure') || contains(needs.*.result, 'cancelled'))",
}
_PUBLISHER = re.compile(
    r"\bhelm\s+push\b|\bimagetools\s+create\b|\bcosign\s+(sign|attest|attach)|"
    r"\bdocker\s+(image\s+)?push\b|--push\b|\bgh\s+release\s+(create|upload|edit|delete)|"
    r"\bgit\s+push\b|\b(crane|skopeo|oras|regctl)\s|--method\s|\s-X\s*(POST|PUT|PATCH|DELETE)|"
    r"release_publish\.py\s+publish\b")
_PUBLISH = ('python3 -X utf8 scripts/tools/dx/release_publish.py publish --version "$VERSION" '
            '--revision "$REVISION" --dir .build/release')
_SCAN = ('python3 -X utf8 scripts/tools/dx/release_publish.py scan --image "$IMAGE" '
         '--digest "$DIGEST" --out .build/digests')
_STAMP = 'python3 -X utf8 scripts/tools/dx/stamp_release.py "$VERSION"'
_NOTES = 'python3 -X utf8 scripts/tools/dx/release_notes.py --version "$VERSION" --out .build/notes'


def _run(step: dict) -> str:
    return "\n".join(ln for ln in str(step.get("run") or "").splitlines()
                     if not ln.lstrip().startswith("#")).strip()


def _index(steps: list, pred) -> int:
    found = [i for i, s in enumerate(steps) if pred(s)]
    return found[0] if len(found) == 1 else -1


def problems(doc: dict) -> list[str]:
    out: list[str] = []

    def want(ok: bool, message: str) -> None:
        if not ok:
            out.append(message)

    jobs = doc["jobs"]
    trigger = doc.get(True, doc.get("on"))
    want(set(trigger) == {"workflow_dispatch", "schedule"}, f"started by {sorted(trigger)}")
    want(doc.get("permissions") == {"contents": "read"}, "the workflow's own permissions")
    want(doc.get("concurrency") == {"group": "release", "cancel-in-progress": False}, "concurrency")
    want("defaults" not in doc, "`defaults:` can change every shell")
    want(set(jobs) == set(PERMISSIONS), f"jobs are {sorted(jobs)}")

    for name, job in jobs.items():
        steps = job.get("steps") or []
        want(job.get("permissions") == PERMISSIONS.get(name), f"{name}: permissions")
        want(job.get("if") == CONDITIONS.get(name), f"{name}: `if:` is {job.get('if')!r}")
        want(job.get("environment") == ("release" if name == "publish" else None),
             f"{name}: environment")
        want("continue-on-error" not in job, f"{name}: continue-on-error")
        for step in steps:
            where = f"{name} / {step.get('name') or step.get('uses')}"
            want("continue-on-error" not in step, f"{where}: continue-on-error")
            want(not re.search(r"\b(always|failure|cancelled|success)\s*\(", str(step.get("if") or "")),
                 f"{where}: runs after a failed gate")
            want("GITHUB_ENV" not in _run(step) and "GITHUB_PATH" not in _run(step),
                 f"{where}: changes later steps")
            if _PUBLISHER.search(_run(step)):
                want(name == "publish" and _run(step) == _PUBLISH, f"{where}: publishes")

    # publish
    job = jobs["publish"]
    want(set(job["needs"]) == {"plan", "build", "charts", "assets", "install"},
         f"publish needs {job['needs']}")
    one = [s for s in job["steps"] if _run(s) == _PUBLISH]
    want(len(one) == 1 and "if" not in one[0], "publish: one unconditional publishing step")
    if one:
        want(one[0]["env"]["VERSION"] == VERSION, "publish: VERSION")
        want(one[0]["env"]["REVISION"] == "${{ github.sha }}", "publish: REVISION")

    # build
    job = jobs["build"]
    steps = job["steps"]
    images = [row["image"] for row in job["strategy"]["matrix"]["include"]]
    want(sorted(images) == sorted(rp.IMAGES), f"builds {images}")
    build = _index(steps, lambda s: str(s.get("uses") or "").startswith("docker/build-push-action@"))
    scan = _index(steps, lambda s: _run(s) == _SCAN)
    smoke = _index(steps, lambda s: "smoke_da_tools_image.sh" in _run(s))
    hand_over = _index(steps, lambda s: str(s.get("uses") or "").startswith("actions/upload-artifact@"))
    want(0 <= build < smoke < scan < hand_over, "build: build, smoke, scan, hand over, in this order")
    if min(build, smoke, scan, hand_over) >= 0:
        with_ = steps[build]["with"]
        want(str(with_["tags"]).strip() == CANDIDATE, f"build: tags {with_['tags']!r}")
        want("outputs" not in with_, "build: outputs:")
        args = [ln.strip() for ln in str(with_["build-args"]).splitlines()]
        want(f"VERSION=v{VERSION}" in args and "GIT_SHA=${{ github.sha }}" in args,
             f"build: build-args {args}")
        want(steps[build].get("id") == "build" and "if" not in steps[build], "build: the build step")
        want(steps[scan]["env"]["DIGEST"] == BUILT and "if" not in steps[scan]
             and steps[scan]["env"]["IMAGE"] == "${{ matrix.image }}", "build: scans something else")
        want(steps[smoke]["env"]["DIGEST"] == BUILT
             and steps[smoke].get("if") == "matrix.image == 'da-tools'"
             and _run(steps[smoke]) == 'bash scripts/ops/smoke_da_tools_image.sh "${IMG}@${DIGEST}"',
             "build: the da-tools smoke test")
        want(steps[hand_over]["with"]["path"] == ".build/digests/${{ matrix.image }}",
             "build: hands over something the scan did not write")

    # charts
    runs = "\n".join(_run(s) for s in jobs["charts"]["steps"])
    packaged = re.findall(r"^helm package helm/(\S+) ", runs, re.MULTILINE)
    want(sorted(packaged) == sorted(rp.CHARTS), f"packages {packaged}")
    want(-1 < runs.find("stamp_release.py") < runs.find("release_publish.py pin-charts")
         < runs.find("helm package"), "charts: stamp, pin, package, in this order")
    want("bash scripts/ops/smoke_release_charts.sh .build/charts \"$VERSION\"" in
         [_run(s) for s in jobs["install"]["steps"]], "install: does not install the charts")

    # the release text: written for a rehearsal too, from the planned version
    text = [s for s in jobs["plan"]["steps"] if _run(s) == _NOTES]
    want(len(text) == 1 and "if" not in text[0]
         and text[0]["env"]["VERSION"] == "${{ steps.plan.outputs.version }}", "plan: no release notes")

    # the version
    for name in ("build", "charts", "assets"):
        stamp = [s for s in jobs[name]["steps"] if _STAMP in _run(s).splitlines()]
        want(len(stamp) == 1 and stamp[0]["env"]["VERSION"] == VERSION and "if" not in stamp[0],
             f"{name}: does not stamp the planned version")
        want("plan" in ([jobs[name]["needs"]] if isinstance(jobs[name]["needs"], str)
                        else jobs[name]["needs"]), f"{name}: needs plan")
    return out


def _doc() -> dict:
    return load_workflow(WORKFLOW)


def test_release_yaml_publishes_only_behind_every_gate() -> None:
    assert problems(_doc()) == []


def _step(doc: dict, job: str, text: str) -> dict:
    (step,) = [s for s in doc["jobs"][job]["steps"] if text in str(s)]
    return step


def _swap(doc: dict, job: str, first: str, second: str) -> None:
    steps = doc["jobs"][job]["steps"]
    a, b = _step(doc, job, first), _step(doc, job, second)
    i, j = steps.index(a), steps.index(b)
    steps[i], steps[j] = b, a


def _add(doc: dict, job: str, run: str) -> None:
    doc["jobs"][job]["steps"].append({"run": run})


MUTATIONS = {
    "tag-trigger": lambda d: d.__setitem__(True, {"push": {"tags": ["v*"]}}),
    "publish-without-environment": lambda d: d["jobs"]["publish"].pop("environment"),
    "publish-in-a-rehearsal": lambda d: d["jobs"]["publish"].pop("if"),
    "publish-after-a-failure": lambda d: d["jobs"]["publish"].__setitem__("if", "always()"),
    "publish-skips-install": lambda d: d["jobs"]["publish"]["needs"].remove("install"),
    "build-can-write-contents": lambda d: d["jobs"]["build"]["permissions"].update(contents="write"),
    "assets-can-sign": lambda d: d["jobs"]["assets"]["permissions"].update({"id-token": "write"}),
    "formal-tag-at-build": lambda d: _step(d, "build", "build-push-action")["with"].update(
        tags="${{ env.REGISTRY }}/x/y:v1"),
    "scan-another-digest": lambda d: _step(d, "build", "release_publish.py scan")["env"].update(
        DIGEST="${{ steps.other.outputs.digest }}"),
    "scan-may-fail": lambda d: _step(d, "build", "release_publish.py scan").update(
        {"continue-on-error": True}),
    "scan-or-true": lambda d: _step(d, "build", "release_publish.py scan").update(run=_SCAN + " || true"),
    "smoke-after-scan": lambda d: _swap(d, "build", "smoke_da_tools", "release_publish.py scan"),
    "an-image-left-out": lambda d: d["jobs"]["build"]["strategy"]["matrix"]["include"].pop(),
    "a-chart-left-out": lambda d: _step(d, "charts", "helm package").update(run="helm package helm/da-portal -d x"),
    "package-before-pin": lambda d: _swap(d, "charts", "pin-charts", "helm package"),
    "unstamped-build": lambda d: d["jobs"]["build"]["steps"].remove(_step(d, "build", "stamp_release")),
    "push-elsewhere": lambda d: _add(d, "charts", "helm push x.tgz oci://y"),
    "release-elsewhere": lambda d: _add(d, "assets", "gh release create v1"),
    "publish-twice": lambda d: _add(d, "build", _PUBLISH),
    "no-notes": lambda d: d["jobs"]["plan"]["steps"].remove(_step(d, "plan", "release_notes.py")),
    "notes-not-rehearsed": lambda d: _step(d, "plan", "release_notes.py").update({"if": "false"}),
    "env-injection": lambda d: _add(d, "build", 'echo X=1 >> "$GITHUB_ENV"'),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_control_each_way_around_the_gates_is_seen(name: str) -> None:
    doc = copy.deepcopy(_doc())
    MUTATIONS[name](doc)
    assert problems(doc), name


#: Trivy v0.74.0 reads these from its working directory with no flag. The
#: release scan runs in an empty one; the nightly and PR scans run in the
#: checkout and must keep predicting it.
@pytest.mark.parametrize("name", ["trivy.yaml", "trivy-secret.yaml"])
def test_no_trivy_config_at_the_repo_root(name: str) -> None:
    out = subprocess.run(["git", "ls-files", "--", name], cwd=ROOT, capture_output=True,
                         encoding="utf-8", timeout=60, check=True)
    assert out.stdout == ""


def test_the_install_smoke_covers_every_published_chart() -> None:
    text = (ROOT / "scripts" / "ops" / "smoke_release_charts.sh").read_text(encoding="utf-8")
    assert sorted(re.findall(r"^install ([a-z-]+)", text, re.MULTILINE)) == sorted(rp.CHARTS)


def test_every_image_is_built_from_a_dockerfile_that_exists() -> None:
    for row in _doc()["jobs"]["build"]["strategy"]["matrix"]["include"]:
        assert (ROOT / row["file"]).is_file() and (ROOT / row["context"]).is_dir(), row
