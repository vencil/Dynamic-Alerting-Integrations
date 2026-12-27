"""The `--deploy helm` pipelines refuse before they write (#4570).

Two gaps the #4646 blind review left, each held here:

1. The PR stage only ran `validate-config`; the first `confd-split` ran in
   the apply stage, after merge. A path that cannot be a ConfigMap key, or one
   file over 512 KiB, was refused only once it had landed. Both validate jobs
   now run the same split into a throwaway directory. The GitLab step is read
   out of the generated pipeline and run as GitLab would, with `da-tools`
   resolving to this checkout's dispatcher and da-guard.
2. GitLab wrote the shards (`apply-shards`) before asking the pinned chart
   whether it mounts them (`apply`), so a refused chart left shards nobody
   mounts. The probe is now its own job, `check-chart`, that `apply-shards`
   needs.

Not held here, because it was not a gap: `apply-shards` started after
`split-config`'s artifacts expired never reaches kubectl. GitLab fails the job
before its script ("could not retrieve the needed artifacts"), so the
pipeline's own message already names the cause; the docs say what to do.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
INIT = REPO / "scripts" / "tools" / "ops" / "init_project.py"
DISPATCH = REPO / "scripts" / "tools" / "ops" / "guard_dispatch.py"
TIMEOUT_S = 300

_GL = Path(".gitlab-ci.d") / "dynamic-alerting.yml"
_GH = Path(".github") / "workflows" / "dynamic-alerting.yaml"
_SPLIT = "guard confd-split"


def _init(out: Path, deploy: str) -> None:
    proc = subprocess.run(
        [sys.executable, str(INIT), "--ci", "both", "--deploy", deploy,
         "--tenants", "t-one", "--rule-packs", "mariadb", "--non-interactive",
         "-o", str(out)],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr[-800:]


def _gitlab(out: Path) -> dict:
    return yaml.safe_load((out / _GL).read_text(encoding="utf-8"))


def _validate_split_item(doc: dict) -> str:
    """The one `script:` item of `validate-config` that runs the split."""
    hits = [s for s in doc["validate-config"]["script"] if _SPLIT in s]
    assert len(hits) == 1, f"expected one split step in validate-config, got {len(hits)}"
    return hits[0]


def _shim(bin_dir: Path, body: str) -> None:
    bin_dir.mkdir(exist_ok=True)
    p = bin_dir / "da-tools"
    p.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)


def _run_item(cwd: Path, item: str, bin_dir: Path, config_dir: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
               CONFIG_DIR=config_dir, DA_TOOLS_IMAGE="example/da-tools:old")
    # Resolved, never the bare name: on Windows a bare `bash` is WSL's
    # (tests/shared/test_platform_fs.py).
    bash = shutil.which("bash")
    assert bash, "the generated CI step is bash: no bash on PATH to run it"
    return subprocess.run([bash, "-e", "-c", item], cwd=str(cwd), capture_output=True,
                          text=True, encoding="utf-8", env=env, timeout=TIMEOUT_S)


@pytest.fixture
def helm_repo(tmp_path) -> Path:
    out = tmp_path / "repo"
    _init(out, "helm")
    return out


@pytest.fixture
def dispatcher(tmp_path, da_guard_env) -> Path:
    """`da-tools` on PATH as this checkout's guard dispatcher and da-guard."""
    bin_dir = tmp_path / "bin"
    _shim(bin_dir, f'[ "$1" = guard ] && shift\nexec "{sys.executable}" "{DISPATCH}" "$@"\n')
    return bin_dir


def test_the_validate_split_passes_the_tree_init_wrote(helm_repo, dispatcher):
    doc = _gitlab(helm_repo)
    run = _run_item(helm_repo, _validate_split_item(doc), dispatcher,
                    doc["variables"]["CONFIG_DIR"])
    assert run.returncode == 0, run.stdout + run.stderr


def test_the_validate_split_refuses_a_file_over_512_kib(helm_repo, dispatcher):
    doc = _gitlab(helm_repo)
    config_dir = doc["variables"]["CONFIG_DIR"]
    big = helm_repo / config_dir / "t-big.yaml"
    big.write_text("tenants:\n  t-big:\n    _note: '" + "x" * (512 * 1024) + "'\n",
                   encoding="utf-8")
    run = _run_item(helm_repo, _validate_split_item(doc), dispatcher, config_dir)
    assert run.returncode == 1, run.stdout + run.stderr
    assert "t-big.yaml" in run.stderr, run.stderr


def test_an_image_without_confd_split_is_red_and_named(helm_repo, tmp_path):
    """Fail-closed, as the apply stage: an image too old to split has not
    answered, so the step stays red with one line naming the image."""
    bin_dir = tmp_path / "old-bin"
    _shim(bin_dir, "echo \"da-tools: unknown guard subcommand 'confd-split'\" >&2\nexit 2\n")
    doc = _gitlab(helm_repo)
    run = _run_item(helm_repo, _validate_split_item(doc), bin_dir,
                    doc["variables"]["CONFIG_DIR"])
    assert run.returncode == 1, run.stdout + run.stderr
    assert "example/da-tools:old) is too old" in run.stderr, run.stderr


def test_the_split_artifacts_are_readable_by_another_user(helm_repo, dispatcher):
    """GitLab restores an artifact with the owner and mode it was saved with, and
    `confd-split` writes 0600: a kubectl or helm image that runs as another
    non-root user could not open the files (measured with GitLab's own
    archiver, #4869)."""
    doc = _gitlab(helm_repo)
    job = doc["split-config"]
    (item,) = job["script"]
    env_ns = f'MONITORING_NS="{doc["variables"]["MONITORING_NS"]}"\n'
    run = _run_item(helm_repo, env_ns + item, dispatcher, doc["variables"]["CONFIG_DIR"])
    assert run.returncode == 0, run.stdout + run.stderr
    (out,) = job["artifacts"]["paths"]
    root = helm_repo / out
    files = [p for p in root.rglob("*") if p.is_file()]
    assert {"configmaps.yaml", "values.yaml"} <= {p.name for p in files}
    closed = [f"{p}: {stat.filemode(p.stat().st_mode)}" for p in files
              if not p.stat().st_mode & stat.S_IROTH]
    closed += [f"{d}: {stat.filemode(d.stat().st_mode)}" for d in (root, root.parent)
               if d.stat().st_mode & 0o005 != 0o005]
    assert not closed, closed


def test_both_validate_jobs_split_under_either_deploy(tmp_path, helm_repo, da_guard_env):
    kust = tmp_path / "k"
    _init(kust, "kustomize")
    gh = yaml.safe_load((helm_repo / _GH).read_text(encoding="utf-8"))
    steps = [s.get("run", "") for s in gh["jobs"]["validate"]["steps"]]
    split = [s for s in steps if _SPLIT in s]
    assert len(split) == 1, "the GitHub validate job must run the split once"
    assert '-v "$out:/data/out"' in split[0], split[0]
    # The image runs as nonroot; `mktemp -d` makes a 0700 directory the runner
    # owns, so without --user the container cannot write the shards and every
    # helm PR goes red.
    assert '--user "$(id -u):$(id -g)"' in split[0], split[0]
    assert "--namespace" not in split[0]  # the namespace changes no verdict
    # kustomize splits too, and compares the result with its committed copy
    # (tests/ops/test_init_rendered_shards.py runs that comparison).
    kgh = yaml.safe_load((kust / _GH).read_text(encoding="utf-8"))
    assert len([s for s in kgh["jobs"]["validate"]["steps"] if _SPLIT in s.get("run", "")]) == 1
    assert len([s for s in _gitlab(kust)["validate-config"]["script"] if _SPLIT in s]) == 1


def _needs(doc: dict, job: str) -> set[str]:
    seen: set[str] = set()
    todo = [job]
    while todo:
        for n in doc[todo.pop()].get("needs") or []:
            if n not in seen:
                seen.add(n)
                todo.append(n)
    return seen


def test_gitlab_asks_the_chart_before_it_writes_a_shard(helm_repo):
    doc = _gitlab(helm_repo)
    probe = [j for j, v in doc.items()
             if isinstance(v, dict) and any("da-probe-shard" in s for s in v.get("script") or [])]
    assert probe == ["check-chart"], probe
    assert "check-chart" in _needs(doc, "apply-shards")
    # The probe only renders: no cluster credentials, no manual gate.
    assert "environment" not in doc["check-chart"]
    assert doc["check-chart"]["rules"] == [{"if": "$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH"}]
