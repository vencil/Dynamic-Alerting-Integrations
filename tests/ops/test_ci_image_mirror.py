"""scripts/ops/ci_image_mirror.py and its two ci.yml steps (#4917).

CI pulls the Docker Hub images it needs from GHCR copies, by the same digest,
with Docker Hub blocked in the jobs that pull them. What is held here:

  * the mapping keeps path, tag and digest, and leaves other registries alone;
  * `refs` — the mirror's list, derived from the files that pin the images —
    finds every source and carries a digest on each ref;
  * a compose override names only its own file's services;
  * `sync` copies what the mirror lacks and nothing else;
  * in ci.yml, a job that pulls from the mirror waits for the job that fills
    it, may read packages, and switches to the mirror before anything else.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))
import ci_image_mirror as cim  # noqa: E402

SCRIPT = ROOT / "scripts" / "ops" / "ci_image_mirror.py"
CI = ROOT / ".github" / "workflows" / "ci.yml"
MIRROR = "ghcr.io/example/ci-mirror"
DIGEST = "sha256:" + "ab" * 32


@pytest.mark.parametrize("ref, want", [
    (f"nginx:1.27-alpine@{DIGEST}", f"{MIRROR}/library/nginx:1.27-alpine@{DIGEST}"),
    (f"prom/alertmanager:v0.35.1@{DIGEST}", f"{MIRROR}/prom/alertmanager:v0.35.1@{DIGEST}"),
    (f"docker.io/stackrox/kube-linter:v1@{DIGEST}", f"{MIRROR}/stackrox/kube-linter:v1@{DIGEST}"),
    (f"docker.io/busybox:1@{DIGEST}", f"{MIRROR}/library/busybox:1@{DIGEST}"),
    (f"quay.io/prometheuscommunity/postgres-exporter:v1@{DIGEST}",
     f"quay.io/prometheuscommunity/postgres-exporter:v1@{DIGEST}"),
    (f"icr.io/db2_community/db2:11.5.9.0@{DIGEST}", f"icr.io/db2_community/db2:11.5.9.0@{DIGEST}"),
    # No tag, no empty one: `…/nginx:@sha256:…` is not a ref (CodeRabbit, PR #4923).
    (f"nginx@{DIGEST}", f"{MIRROR}/library/nginx@{DIGEST}"),
    (f"prom/alertmanager@{DIGEST}", f"{MIRROR}/prom/alertmanager@{DIGEST}"),
    ("nginx", f"{MIRROR}/library/nginx"),
])
def test_mirror_ref_keeps_path_tag_and_digest(ref, want):
    assert cim.mirror_ref(ref, MIRROR) == want


def test_without_a_mirror_every_ref_is_itself():
    ref = f"nginx:1.27-alpine@{DIGEST}"
    assert cim.mirror_ref(ref, None) == ref
    assert cim.mirror_ref(ref, "") == ref


def test_refs_reads_every_source_and_each_ref_is_pinned():
    refs = cim.refs()
    assert refs and not cim.undigested(refs), cim.undigested(refs)
    assert all(cim.on_docker_hub(r) for r in refs)
    want = {cim.am_image(), cim.prom_image(), cim.vmauth_image()}
    want |= {r for r in subprocess.run([shutil.which("bash") or "bash", str(cim.QUERIES_RUNTIME), "--images"], capture_output=True,
                                       text=True, encoding="utf-8", timeout=60, check=True).stdout.split()
             if cim.on_docker_hub(r)}
    for compose in cim.COMPOSE_FILES:
        want |= {svc["image"] for svc in yaml.safe_load(compose.read_text(encoding="utf-8"))["services"].values()
                 if "image" in svc}
    registry = yaml.safe_load(cim.REGISTRY.read_text(encoding="utf-8"))
    for pack in registry["packs"].values():
        for e in pack.get("exporters") or []:
            for entry in (e, e.get("server")):
                if entry and cim.on_docker_hub(entry["image"]):
                    want.add(f"{entry['image']}:{entry['tag']}@{entry['digest']}")
    assert set(refs) == want


def test_a_ref_without_a_digest_stops_the_run(monkeypatch, capsys):
    monkeypatch.setattr(cim, "refs", lambda: ["nginx:1.27-alpine", f"redis:7@{DIGEST}"])
    assert cim.main(["refs"]) == 1
    assert "nginx:1.27-alpine is pulled by CI with no @sha256 digest" in capsys.readouterr().err


def test_a_compose_override_names_only_its_own_services(tmp_path):
    compose = tmp_path / "c.yml"
    compose.write_text(yaml.safe_dump({"services": {
        "a": {"image": f"nginx:1@{DIGEST}"}, "b": {"build": "."},
        "c": {"image": f"quay.io/x/y:1@{DIGEST}"}}}), encoding="utf-8")
    assert cim.compose_override(compose, MIRROR) == {"services": {
        "a": {"image": f"{MIRROR}/library/nginx:1@{DIGEST}"},
        "c": {"image": f"quay.io/x/y:1@{DIGEST}"}}}
    assert cim.compose_override(compose, None) == {"services": {}}


def _fake_crane(tmp_path: Path, mirrored: set[str]) -> tuple[str, Path]:
    """A crane that knows *mirrored* refs and records each copy."""
    log = tmp_path / "copies"
    have = tmp_path / "have"
    have.write_text("\n".join(mirrored) + "\n", encoding="utf-8")
    crane = tmp_path / "crane"
    crane.write_text(f"""#!/usr/bin/env bash
case "$1" in
  digest) grep -qxF "$2" {have} && echo "${{2##*@}}" && exit 0; exit 1 ;;
  copy) shift; echo "$*" >> {log}; echo "${{2%%@*}}@${{1##*@}}" >> {have}; exit 0 ;;
esac
exit 3
""", encoding="utf-8")
    crane.chmod(crane.stat().st_mode | stat.S_IEXEC)
    return str(crane), log


def test_sync_copies_only_what_the_mirror_lacks(tmp_path, capsys):
    there = f"prom/alertmanager:v1@{DIGEST}"
    missing = f"nginx:1.27-alpine@sha256:{'cd' * 32}"
    crane, log = _fake_crane(tmp_path, {cim.mirror_ref(there, MIRROR)})
    assert cim.sync([there, missing], MIRROR, crane) == 0
    # --jobs 1: a package's first manifests pushed in parallel were DENIED by GHCR (#4917).
    assert log.read_text(encoding="utf-8").split() == [
        f"nginx@sha256:{'cd' * 32}", f"{MIRROR}/library/nginx:1.27-alpine", "--jobs", "1"]
    assert "2 refs, 1 copied, 1 already mirrored" in capsys.readouterr().out


def test_sync_copies_a_digest_only_ref_from_its_repository_by_its_digest(tmp_path, capsys):
    # The source keeps its repository (not `@sha256:…`), and the target is written by its
    # digest, not as the `:latest` crane assumes for a bare name (CodeRabbit, PR #4923).
    ref = f"nginx@{DIGEST}"
    crane, log = _fake_crane(tmp_path, set())
    assert cim.sync([ref], MIRROR, crane) == 0
    assert log.read_text(encoding="utf-8").split() == [
        f"nginx@{DIGEST}", f"{MIRROR}/library/nginx@{DIGEST}", "--jobs", "1"]
    assert "1 refs, 1 copied, 0 already mirrored" in capsys.readouterr().out


def test_sync_refuses_a_copy_that_does_not_resolve_to_the_pin(tmp_path):
    crane = tmp_path / "crane"
    crane.write_text("#!/usr/bin/env bash\n[[ $1 == digest ]] && exit 1\nexit 0\n", encoding="utf-8")
    crane.chmod(crane.stat().st_mode | stat.S_IEXEC)
    with pytest.raises(cim.CannotRun, match="does not resolve"):
        cim.sync([f"nginx:1@{DIGEST}"], MIRROR, str(crane))


def test_the_cli_runs_from_anywhere():
    out = subprocess.run([sys.executable, str(SCRIPT), "mirror-ref", f"nginx:1@{DIGEST}"],
                         capture_output=True, text=True, encoding="utf-8", cwd="/",
                         env={**os.environ, cim.MIRROR_ENV: MIRROR}, timeout=60, check=True).stdout
    assert out.strip() == f"{MIRROR}/library/nginx:1@{DIGEST}"


# ── ci.yml wiring ────────────────────────────────────────────────────────────

USE_STEP = "bash scripts/ops/ci_image_mirror_use.sh"
SYNC_STEP = "bash scripts/ops/ci_image_mirror_sync.sh"


def _jobs() -> dict:
    return yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]


def _runs(job: dict) -> list[str]:
    return [s.get("run", "") for s in job.get("steps", [])]


def _needs(job: dict) -> list[str]:
    needs = job.get("needs") or []
    return [needs] if isinstance(needs, str) else needs


def test_the_mirror_job_is_the_one_that_writes_packages():
    jobs = _jobs()
    writers = {name for name, job in jobs.items() if (job.get("permissions") or {}).get("packages") == "write"}
    assert writers == {"image-mirror"}
    assert SYNC_STEP in _runs(jobs["image-mirror"])


def test_every_job_on_the_mirror_waits_for_it_and_switches_first():
    """A job that pulls from the mirror before it is filled pulls nothing on a
    bump PR; one that switches after a pull has already gone to Docker Hub."""
    users = {name: job for name, job in _jobs().items() if USE_STEP in _runs(job)}
    assert {"lint-rule-packs", "exporter-queries", "exporter-capture", "python-tests-run",
            "federation-e2e"} <= set(users)
    for name, job in users.items():
        assert "image-mirror" in _needs(job), name
        assert (job.get("permissions") or {}).get("packages") == "read", name
        steps = job["steps"]
        assert "actions/checkout@" in steps[0].get("uses", ""), name
        assert steps[1].get("run") == USE_STEP, f"{name}: the mirror step is not the first after checkout"


def test_a_job_that_pulls_a_docker_hub_image_is_on_the_mirror():
    """The scripts that pull the mirrored images run only in jobs on the mirror."""
    # `--list` / `--images` only print; any other argument runs the images.
    puller = re.compile(r"(exporter_queries_runtime|exporter_capture_runtime)\.sh\s+(?!--list|--images)\S"
                        r"|federation_e2e_run\.sh|ci_image_mirror\.py am-image"
                        r"|check_promtool_matches_image\.sh")
    pulling = set()
    for name, job in _jobs().items():
        if puller.search("\n".join(_runs(job))):
            pulling.add(name)
            assert USE_STEP in _runs(job), f"{name} pulls Docker Hub images and is not on the mirror"
    assert {"lint-rule-packs", "exporter-queries", "exporter-capture", "federation-e2e", "python-tests-run"} <= pulling, pulling


def _installs_pyyaml(run: str) -> bool:
    """A `pip install` line that names PyYAML, or `-r` a file that lists it."""
    for line in re.findall(r"pip install([^\n]*)", run):
        if re.search(r"\bpyyaml\b", line, re.IGNORECASE):
            return True
        for rel in re.findall(r"(?:^|\s)-r\s+(\S+)", line):
            listed = (ROOT / rel).read_text(encoding="utf-8")
            if re.search(r"^pyyaml\b", listed, re.IGNORECASE | re.MULTILINE):
                return True
    return False


@pytest.mark.parametrize("run, installs", [
    ("pip install pyyaml -c requirements/ci-constraints.txt", True),
    ("pip install -r requirements/sets/test.txt", True),
    ("pip install -r requirements/sets/docs.txt pyyaml", True),
    ("pip install -c requirements/ci-constraints.txt pytest", False),
    ("python3 -m pytest -r requirements/sets/test.txt", False),
])
def test_which_install_lines_bring_pyyaml(run, installs):
    assert _installs_pyyaml(run) is installs


def test_ci_image_mirror_py_runs_only_after_pyyaml_is_installed():
    """ci_image_mirror.py imports PyYAML; the runner's python3 has none until the
    job installs it. Install amtool first ran ahead of Install dependencies and
    died on `No module named 'yaml'` (#4917). federation_e2e_run.sh brings its own
    venv, so only direct calls, ci_image_mirror_sync.sh (Image Mirror ran on the
    runner image's system PyYAML, unpinned, until CodeRabbit flagged it on PR
    #4923) and the runtime scripts' mirror-ref count here."""
    caller = re.compile(r"ci_image_mirror(_sync\.sh|\.py)"
                        r"|(exporter_queries_runtime|exporter_capture_runtime)\.sh")
    seen = 0
    for name, job in _jobs().items():
        installed = False
        for step in job.get("steps", []):
            run = step.get("run", "") or ""
            if caller.search(run):
                seen += 1
                assert installed, f"{name}: step {step.get('name')!r} runs ci_image_mirror.py before PyYAML is installed"
            if _installs_pyyaml(run):
                installed = True
    assert seen >= 5, seen
