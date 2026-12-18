"""scripts/ops/portal_nginx_load_check.sh (#4828 F7): the portal's nginx
configs loaded by the da-portal image's own nginx.

CI runs it on the image it just built (component-docker-build.yaml, the
da-portal leg). Here `docker` is a stand-in that records what each
`nginx -t` would have loaded, so the script's own work is checked without an
image: that each config reaches nginx whole (the ConfigMap's `default.conf`
equal to what PyYAML reads from the same render), that a refusal is exit 1,
and that a check which loaded nothing is exit 2, never a pass. That nginx
accepts the configs is the CI step's to say, on the real image.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from _workflow_steps import load_workflow

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ops" / "portal_nginx_load_check.sh"
WORKFLOW = REPO / ".github" / "workflows" / "component-docker-build.yaml"
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "tests" / "shared"))

# Records each run: its arguments, and the files of a mounted directory.
FAKE_DOCKER = r"""#!/bin/sh
n=$(ls "$LOG" | wc -l)
d="$LOG/run$n"; mkdir -p "$d"
printf '%s\n' "$@" > "$d/args"
while [ $# -gt 0 ]; do
  if [ "$1" = "-v" ]; then src="${2%%:*}"; cp -R "$src" "$d/mount"; shift; fi
  shift
done
# FAKE_FAIL_RUN=<n> refuses only the n-th run (0-based); FAKE_RC refuses all.
if [ -n "${FAKE_FAIL_RUN:-}" ]; then
  [ "$n" = "$FAKE_FAIL_RUN" ] && exit 1
  exit 0
fi
exit "${FAKE_RC:-0}"
"""


def _helm() -> str:
    helm = shutil.which("helm")
    if not helm:
        from _helm_gate import helm_required
        reason = helm_required()
        if reason:
            pytest.fail(f"{reason}: but `helm` is not on PATH")
        pytest.skip("helm is not on PATH")
    return helm


def _run(tmp_path: Path, *args: str, rc: str = "0", path_dirs: list[str] | None = None,
         fail_run: int | None = None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER, encoding="utf-8")
    docker.chmod(0o755)
    log = tmp_path / "log"
    log.mkdir(exist_ok=True)
    dirs = path_dirs if path_dirs is not None else [str(bin_dir), str(Path(_helm()).parent), "/usr/bin", "/bin"]
    env = {"PATH": os.pathsep.join(dirs), "LOG": str(log), "FAKE_RC": rc}
    if fail_run is not None:
        env["FAKE_FAIL_RUN"] = str(fail_run)
    proc = subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True,
                          encoding="utf-8", env=env, timeout=120, check=False)
    return proc, sorted(log.iterdir())


def _configmap_conf(*helm_args: str) -> str:
    out = subprocess.run([_helm(), "template", "portal", str(REPO / "helm" / "da-portal"), *helm_args,
                          "--show-only", "templates/configmap-nginx.yaml"],
                         capture_output=True, text=True, encoding="utf-8", timeout=120, check=True).stdout
    return yaml.safe_load(out)["data"]["default.conf"]


def test_each_config_reaches_nginx_whole(tmp_path: Path) -> None:
    proc, runs = _run(tmp_path, "img:tag")
    assert proc.returncode == 0, proc.stderr
    assert len(runs) == 3, [r.name for r in runs]
    # 1: the image's own config, no mount.
    assert (runs[0] / "args").read_text(encoding="utf-8").split() == ["run", "--rm", "--entrypoint", "nginx", "img:tag", "-t"]
    assert not (runs[0] / "mount").exists()
    # 2, 3: the ConfigMap's files at the chart's mount point, as PyYAML reads them.
    for run, helm_args in zip(runs[1:], [(), ("--set", "customData.enabled=true")]):
        args = (run / "args").read_text(encoding="utf-8").split()
        assert args[args.index("-v") + 1].endswith(":/etc/nginx/conf.d:ro")
        assert sorted(p.name for p in (run / "mount").iterdir()) == ["default.conf"]
        got = (run / "mount" / "default.conf").read_text(encoding="utf-8")
        assert got.strip() == _configmap_conf(*helm_args).strip()


def test_a_refusal_is_exit_1(tmp_path: Path) -> None:
    proc, runs = _run(tmp_path, "img:tag", rc="1")
    assert proc.returncode == 1
    assert len(runs) == 1   # stops at the first refusal


@pytest.mark.parametrize("fail_run", [1, 2], ids=["helm-defaults", "helm-customData"])
def test_a_refusal_of_a_helm_render_is_exit_1(tmp_path: Path, fail_run: int) -> None:
    # The image's own config passes; nginx refuses one of the ConfigMap
    # renders. That refusal alone must fail the check: a leg that only
    # logged it would pass every chart config nginx cannot load.
    proc, runs = _run(tmp_path, "img:tag", fail_run=fail_run)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert len(runs) == fail_run + 1   # stops at that refusal


def test_no_image_or_no_tool_is_exit_2(tmp_path: Path) -> None:
    proc, _ = _run(tmp_path)
    assert proc.returncode == 2 and "usage" in proc.stderr
    # docker present, helm not: cannot render, so cannot pass.
    proc, runs = _run(tmp_path, "img:tag", path_dirs=[str(tmp_path / "bin"), "/usr/bin", "/bin"])
    if shutil.which("helm", path="/usr/bin:/bin"):
        pytest.skip("helm is in /usr/bin or /bin here; the no-helm case cannot be made")
    assert proc.returncode == 2 and "helm is not on PATH" in proc.stderr
    assert runs == []


def test_the_da_portal_leg_runs_it_after_the_build() -> None:
    wf = load_workflow(WORKFLOW)
    steps = wf["jobs"]["build"]["steps"]
    names = [s.get("name", "") for s in steps]
    run_at = next(i for i, s in enumerate(steps) if "portal_nginx_load_check.sh" in str(s.get("run", "")))
    build_at = names.index("Build image (load, no push)")
    assert run_at > build_at
    step = steps[run_at]
    assert step.get("if") == "matrix.name == 'da-portal'"
    assert "local-pr-test/da-portal:pr" in step["run"]
    # The files it reads start the workflow.
    paths = wf[True]["pull_request"]["paths"] if True in wf else wf["on"]["pull_request"]["paths"]
    assert "helm/da-portal/**" in paths
    assert "scripts/ops/portal_nginx_load_check.sh" in paths
