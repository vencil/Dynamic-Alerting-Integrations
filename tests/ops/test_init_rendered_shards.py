"""`--deploy kustomize` ships the committed split of conf.d (ADR-207, #4477).

The kustomize tree no longer builds a ConfigMap from conf.d itself: the PR
author commits `kustomize/base/rendered/` — conf.d split into immutable
`threshold-config-<hash>` shards by `da-tools guard confd-split` — and the
base lists that file. Three things keep the committed copy equal to conf.d,
each held here by running it, not by matching its text:

1. The CI validate job splits conf.d again and fails on any difference. The
   GitLab step is read out of the generated pipeline and run as GitLab would,
   with `da-tools` resolving to this checkout's dispatcher and da-guard. The
   GitHub steps run the split in docker; they are run here too, with a
   `docker` shim that maps `-v`/`-w` onto host directories and runs the same
   dispatcher, so a step that mounts or copies the wrong thing goes red.
2. init writes `rendered/` itself, so the tree it leaves passes that check.
3. The pre-commit hook `da-render-shards` re-renders on every commit — a
   commit that only deletes a conf.d file included, run through real
   pre-commit — with the same arguments the README gives.

4. #4570: `da-render.yaml` is the one place the namespace and the name
   prefix are said; the out-dir is da-guard's fixed convention, which init's
   one constant is held equal to. Every generated consumer (hook, both CI
   legs, kustomizations, README) reads it, so a unique namespace appears in
   no generated file but it and the shards; and a change to it alone is
   caught by the same comparison. The apply stage applies every object under
   `-n` that namespace, after a full server-side dry run.

Not held here: that a built overlay ships the shards (see
``tests/ops/test_generated_kustomize_build.py``).
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_init_helm_shard_checks import (  # noqa: E402
    DISPATCH,
    INIT,
    TIMEOUT_S,
    _GH,
    _gitlab,
    _run_item,
    _shim,
    _validate_split_item,
)

_RENDERED = "kustomize/base/rendered"
_RENDER_CONFIG = "da-render.yaml"
# #4570: the check splits a copy and compares the out-dir da-render.yaml
# names (`--print out_dir`), never a literal path.
_DIFF = 'diff -ru "$rendered" "$copy/$rendered"'


def _init(out: Path, *extra: str) -> str:
    proc = subprocess.run(
        [sys.executable, str(INIT), "--ci", "both", "--deploy", "kustomize",
         "--tenants", "t-one", "--rule-packs", "mariadb", "--non-interactive",
         "-o", str(out), *extra],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr[-800:]
    return proc.stdout


@pytest.fixture
def kust_repo(tmp_path, da_guard_env) -> Path:
    out = tmp_path / "repo"
    _init(out)
    return out


@pytest.fixture
def dispatcher(tmp_path, da_guard_env) -> Path:
    bin_dir = tmp_path / "bin"
    _shim(bin_dir, f'[ "$1" = guard ] && shift\nexec "{sys.executable}" "{DISPATCH}" "$@"\n')
    return bin_dir


def _validate(repo: Path, bin_dir: Path) -> subprocess.CompletedProcess:
    doc = _gitlab(repo)
    return _run_item(repo, _validate_split_item(doc), bin_dir, doc["variables"]["CONFIG_DIR"])


def _split(repo: Path, out: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(DISPATCH), "confd-split", "--config-dir",
         str(repo / "conf.d"), "--out-dir", str(out), "--namespace", "monitoring",
         "--custom-alert-rules", "configmap"],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr


def _files(d: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(d.iterdir())}


# ── GitHub steps, run ──────────────────────────────────────────────────────
# A `docker` on PATH that does what `docker run --rm [-e K=V] [-v H:C[:ro]]
# [-w C] [--user U] IMAGE da-tools-args...` does for these steps: the
# container's working directory is the host directory its mount maps `-w`
# to (an empty directory when `-w` is unmapped or absent: the image's own
# WORKDIR holds nothing of the repository), and an argument naming a mounted
# container path is mapped the same way. The image is this checkout's
# dispatcher. Not modelled: `:ro` (nothing these steps run through it
# writes) and `--user`.
_DOCKER_SHIM = r'''
import json, os, subprocess, sys, tempfile
args = sys.argv[1:]
assert args and args[0] == "run", args
args = args[1:]
env = dict(os.environ)
mounts, workdir = [], None
while args and args[0].startswith("-"):
    flag = args.pop(0)
    if flag == "--rm":
        continue
    val = args.pop(0)
    if flag == "-e":
        k, _, v = val.partition("=")
        env[k] = v
    elif flag == "-v":
        host, ctr = val.split(":")[:2]
        mounts.append((ctr.rstrip("/"), host))
    elif flag == "-w":
        workdir = val
    elif flag != "--user":
        sys.exit("docker shim: unmodelled option " + flag)
image, rest = args[0], args[1:]
def host_of(p):
    for ctr, host in sorted(mounts, key=lambda m: -len(m[0])):
        if p == ctr or p.startswith(ctr + "/"):
            return host + p[len(ctr):]
    return None
cwd = host_of(workdir) if workdir else None
if cwd is None:
    cwd = tempfile.mkdtemp(prefix="docker-shim-wd-")
rest = [host_of(a) or a for a in rest]
assert rest[:1] == ["guard"], rest
cfg = json.loads(os.environ["DOCKER_SHIM_CFG"])
sys.exit(subprocess.run([cfg["python"], cfg["dispatch"], *rest[1:]], cwd=cwd, env=env).returncode)
'''


def _docker(bin_dir: Path) -> Path:
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "docker_shim.py").write_text(_DOCKER_SHIM, encoding="utf-8")
    p = bin_dir / "docker"
    p.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{bin_dir / "docker_shim.py"}" "$@"\n',
                 encoding="utf-8")
    p.chmod(0o755)
    return bin_dir


def _gh_step(repo: Path, job: str, name: str) -> str:
    gh = yaml.safe_load((repo / _GH).read_text(encoding="utf-8"))
    hits = [st["run"] for st in gh["jobs"][job]["steps"] if st.get("name", "").startswith(name)]
    assert len(hits) == 1, (job, name, [st.get("name") for st in gh["jobs"][job]["steps"]])
    return hits[0]


def _run_gh(workspace: Path, repo: Path, run: str, bin_dir: Path, **extra_env: str
            ) -> tuple[subprocess.CompletedProcess, Path]:
    """Run a GitHub `run:` body as the runner would: `${{ }}` expressions
    substituted, the workflow's `env:` set, `bash -e` (GitHub's default
    `bash -e {0}` for a `run:` with no `shell:`, which this workflow sets
    nowhere: no pipefail), from the
    workspace. Returns the run and the `$GITHUB_ENV` file it appended to."""
    gh = yaml.safe_load((repo / _GH).read_text(encoding="utf-8"))
    image = "example/da-tools:old"
    body = (run.replace("${{ env.DA_TOOLS_IMAGE }}", image)
            .replace("${{ github.workspace }}", str(workspace)))
    assert "${{" not in body, body
    github_env = bin_dir / "github_env"
    github_env.write_text("", encoding="utf-8")
    env = dict(os.environ, **{k: str(v) for k, v in gh["env"].items()})
    env.update(PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
               DA_TOOLS_IMAGE=image, GITHUB_ENV=str(github_env),
               DOCKER_SHIM_CFG=json.dumps({"python": sys.executable, "dispatch": str(DISPATCH)}))
    env.pop("MONITORING_NS", None)  # the host's own, if any: the runner has none
    env.update(extra_env)
    bash = shutil.which("bash")
    assert bash
    proc = subprocess.run([bash, "-e", "-c", body], cwd=str(workspace),
                          capture_output=True, text=True, encoding="utf-8", env=env,
                          timeout=TIMEOUT_S)
    return proc, github_env


_GH_SPLIT_STEP = "Refuse a conf.d whose committed shards"
_GH_READ_STEP = "Read the namespace and out-dir from"


# ── 2. init writes the split ───────────────────────────────────────────────
def test_init_writes_the_split_of_the_conf_d_it_wrote(kust_repo, tmp_path):
    fresh = tmp_path / "fresh"
    _split(kust_repo, fresh)
    assert _files(kust_repo / _RENDERED) == _files(fresh)
    assert set(_files(fresh)) == {"configmaps.yaml", "custom-alert-rules.yaml", "values.yaml"}


def test_the_rendered_files_are_in_the_init_ledger(kust_repo):
    """A re-run of init must know it wrote them, as every other file it writes."""
    ledger = yaml.safe_load((kust_repo / ".da-init.yaml").read_text(encoding="utf-8"))
    text = yaml.safe_dump(ledger)
    for name in ("configmaps.yaml", "custom-alert-rules.yaml", "values.yaml"):
        assert f"{_RENDERED}/{name}" in text, text


def test_the_base_lists_the_shards_and_the_rules_and_nothing_else(kust_repo):
    base = yaml.safe_load((kust_repo / "kustomize/base/kustomization.yaml")
                          .read_text(encoding="utf-8"))
    assert base["resources"] == ["rendered/configmaps.yaml", "rendered/custom-alert-rules.yaml"], base
    assert "configMapGenerator" not in base, base


# ── 1. the validate job refuses a stale copy ───────────────────────────────
def test_the_validate_check_passes_the_tree_init_wrote(kust_repo, dispatcher):
    run = _validate(kust_repo, dispatcher)
    assert run.returncode == 0, run.stdout + run.stderr


def test_a_conf_d_change_without_a_re_render_is_refused(kust_repo, dispatcher):
    (kust_repo / "conf.d" / "t-two.yaml").write_text("tenants:\n  t-two: {}\n",
                                                     encoding="utf-8")
    run = _validate(kust_repo, dispatcher)
    assert run.returncode == 1, run.stdout + run.stderr
    assert f"{_RENDERED} is not the split of conf.d" in run.stderr, run.stderr
    assert "t-two.yaml" in run.stdout, run.stdout  # the diff names what changed


def test_a_hand_edit_of_the_rendered_shards_is_refused(kust_repo, dispatcher):
    cms = kust_repo / _RENDERED / "configmaps.yaml"
    cms.write_text(cms.read_text(encoding="utf-8").replace("t-one", "t-uno"),
                   encoding="utf-8")
    run = _validate(kust_repo, dispatcher)
    assert run.returncode == 1, run.stdout + run.stderr
    assert f"{_RENDERED} is not the split of conf.d" in run.stderr, run.stderr


def test_the_command_the_check_names_makes_it_pass(kust_repo, dispatcher):
    """The refusal tells the author what to run; running it (as written, in the
    repo root) must turn the check green."""
    (kust_repo / "conf.d" / "t-two.yaml").write_text("tenants:\n  t-two: {}\n",
                                                     encoding="utf-8")
    run = _validate(kust_repo, dispatcher)
    m = re.search(r"Re-render and commit it: (da-tools guard confd-split [^(]+?) \(", run.stderr)
    assert m, run.stderr
    argv = shlex.split(m.group(1).replace("$CONFIG_DIR", "conf.d")
                       .replace("$MONITORING_NS", "monitoring"))
    fix = subprocess.run([str(dispatcher / "da-tools"), *argv[1:]], cwd=str(kust_repo),
                         capture_output=True, text=True, encoding="utf-8",
                         timeout=TIMEOUT_S)
    assert fix.returncode == 0, fix.stderr
    run = _validate(kust_repo, dispatcher)
    assert run.returncode == 0, run.stdout + run.stderr


def test_the_github_validate_step_makes_the_same_comparison(kust_repo):
    run = _gh_step(kust_repo, "validate", _GH_SPLIT_STEP)
    assert _DIFF in run, run
    # #4570: the split reads the namespace where the hook does, so it cannot
    # name another one than the committed shards carry.
    assert f'--render-config "{_RENDER_CONFIG}"' in run, run
    gh = yaml.safe_load((kust_repo / _GH).read_text(encoding="utf-8"))
    assert "--namespace" not in run and "MONITORING_NS" not in gh["env"], gh["env"]
    assert _DIFF in _validate_split_item(_gitlab(kust_repo))


def test_the_github_validate_step_runs_green_and_red(kust_repo, tmp_path):
    """Run, not read: green on the tree init wrote, red naming the out-dir on
    a conf.d change without a re-render."""
    bin_dir = _docker(tmp_path / "gh-bin")
    run = _gh_step(kust_repo, "validate", _GH_SPLIT_STEP)
    ok, _ = _run_gh(kust_repo, kust_repo, run, bin_dir)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    (kust_repo / "conf.d" / "t-two.yaml").write_text("tenants:\n  t-two: {}\n", encoding="utf-8")
    bad, _ = _run_gh(kust_repo, kust_repo, run, bin_dir)
    assert bad.returncode == 1, bad.stdout + bad.stderr
    assert f"::error::{_RENDERED} is not the split of conf.d" in bad.stdout, bad.stdout


@pytest.mark.parametrize("cut", [' -w /src', 'cp "da-render.yaml" "$copy/da-render.yaml"'])
def test_the_github_validate_step_needs_its_workdir_and_render_config_copy(kust_repo, tmp_path, cut):
    """The shim is faithful enough to matter: the step without its `-w /src`
    (the image's WORKDIR is not the copy) or without copying da-render.yaml
    into the copy is red, never green."""
    bin_dir = _docker(tmp_path / "gh-bin")
    run = _gh_step(kust_repo, "validate", _GH_SPLIT_STEP)
    assert run.count(cut) >= 1, run
    proc, _ = _run_gh(kust_repo, kust_repo, run.replace(cut, ""), bin_dir)
    assert proc.returncode != 0, proc.stdout + proc.stderr


def _docker_runs(run: str) -> list[str]:
    """Every `docker run` of a `run:` body, continuations joined."""
    return [line.strip() for line in run.replace("\\\n", " ").splitlines()
            if "docker run" in line]


@pytest.mark.parametrize("step", [("validate", _GH_SPLIT_STEP), ("apply", _GH_READ_STEP)])
def test_every_kustomize_docker_run_runs_as_the_runner_user(kust_repo, step):
    """The shim does not model users, so this is asserted on the text, as
    test_init_helm_shard_checks does for helm: the image runs as nonroot and
    `$copy` is a 0700 `mktemp -d` the runner owns, so the split that writes
    into it, and each `--print` that reads it or the checkout, must run as
    the runner's uid:gid or every PR goes red."""
    runs = _docker_runs(_gh_step(kust_repo, *step))
    assert runs, step
    for cmd in runs:
        assert '--user "$(id -u):$(id -g)"' in cmd, cmd


def test_the_github_read_step_exports_the_render_config(kust_repo, tmp_path):
    bin_dir = _docker(tmp_path / "gh-bin")
    proc, github_env = _run_gh(kust_repo, kust_repo, _gh_step(kust_repo, "apply", _GH_READ_STEP), bin_dir)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert github_env.read_text(encoding="utf-8") == (
        f"DA_RENDER_NAMESPACE=monitoring\nDA_RENDERED_DIR={_RENDERED}\n")


@pytest.mark.parametrize("cut", [' -w /src', ':/src:ro'])
def test_the_github_read_step_needs_its_mount_and_workdir(kust_repo, tmp_path, cut):
    bin_dir = _docker(tmp_path / "gh-bin")
    run = _gh_step(kust_repo, "apply", _GH_READ_STEP)
    assert cut in run, run
    proc, github_env = _run_gh(kust_repo, kust_repo, run.replace(cut, ":/elsewhere" if cut.startswith(":") else ""), bin_dir)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert github_env.read_text(encoding="utf-8") == ""


def test_the_github_steps_run_under_an_offset(tmp_path, da_guard_env):
    """`-o alerting/` inside a git repo: both GitHub steps run from the
    repository root (the runner's workspace) and read alerting/da-render.yaml."""
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True, timeout=TIMEOUT_S)
    _init(root / "alerting")
    repo = root / "alerting"
    bin_dir = _docker(tmp_path / "gh-bin")
    split = _gh_step(repo, "validate", _GH_SPLIT_STEP)
    assert f'--render-config "alerting/{_RENDER_CONFIG}"' in split, split
    ok, _ = _run_gh(root, repo, split, bin_dir)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    proc, github_env = _run_gh(root, repo, _gh_step(repo, "apply", _GH_READ_STEP), bin_dir)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert github_env.read_text(encoding="utf-8") == (
        f"DA_RENDER_NAMESPACE=monitoring\nDA_RENDERED_DIR=alerting/{_RENDERED}\n")
    (repo / "conf.d" / "t-two.yaml").write_text("tenants:\n  t-two: {}\n", encoding="utf-8")
    bad, _ = _run_gh(root, repo, split, bin_dir)
    assert bad.returncode == 1, bad.stdout + bad.stderr


def test_an_offset_tree_compares_its_own_rendered_dir(tmp_path, da_guard_env, dispatcher):
    """`-o alerting/` inside a git repo: the check runs from the repo root,
    reads `alerting/da-render.yaml`, and passes on the tree init wrote."""
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True, timeout=TIMEOUT_S)
    _init(root / "alerting")
    doc = _gitlab(root / "alerting")
    item = _validate_split_item(doc)
    assert f'--render-config "alerting/{_RENDER_CONFIG}"' in item, item
    run = _run_item(root, item, dispatcher, doc["variables"]["CONFIG_DIR"])
    assert run.returncode == 0, run.stdout + run.stderr


# ── 4. da-render.yaml is the one place (#4570) ─────────────────────────────
_SSOT_NS = "zz-render-ssot-ns"
_DERIVED = {_RENDER_CONFIG, f"{_RENDERED}/configmaps.yaml", f"{_RENDERED}/custom-alert-rules.yaml"}


def _generated(repo: Path) -> dict[str, str]:
    return {p.relative_to(repo).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(repo.rglob("*")) if p.is_file() and ".git" not in p.parts}


def _split_commands(repo: Path) -> list[str]:
    """Every `confd-split` invocation the hook and both CI legs run, each as
    one line (continuations joined)."""
    texts = [h["entry"] for r in yaml.safe_load(
        (repo / ".pre-commit-config.da.yaml").read_text(encoding="utf-8"))["repos"]
        for h in r["hooks"]]
    if (repo / _GH).exists():
        gh = yaml.safe_load((repo / _GH).read_text(encoding="utf-8"))
        texts += [st["run"] for job in gh["jobs"].values() for st in job["steps"] if "run" in st]
    if (repo / ".gitlab-ci.d/dynamic-alerting.yml").exists():
        gl = _gitlab(repo)
        texts += [item for job in gl.values() if isinstance(job, dict)
                  for item in job.get("script") or []]
    return [line for t in texts for line in t.replace("\\\n", " ").splitlines()
            if "confd-split" in line and not line.lstrip().startswith(("#", "echo", "if "))]


@pytest.mark.parametrize("ci", ["github", "gitlab", "both"])
def test_the_namespace_is_said_only_in_the_render_config(tmp_path, da_guard_env, ci):
    """A namespace no template could hold by accident appears in da-render.yaml
    and the shards derived from it — and in no other file init writes. Any
    consumer that goes back to a literal turns this red."""
    out = tmp_path / "repo"
    proc = subprocess.run(
        [sys.executable, str(INIT), "--ci", ci, "--deploy", "kustomize",
         "--tenants", "t-one", "--rule-packs", "mariadb", "--non-interactive",
         "--namespace", _SSOT_NS, "-o", str(out)],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr[-800:]
    files = _generated(out)
    holders = {rel for rel, text in files.items() if _SSOT_NS in text}
    assert holders == _DERIVED, sorted(holders)
    assert yaml.safe_load(files[_RENDER_CONFIG])["namespace"] == _SSOT_NS


# The split commands each `--ci` writes: the hook's one; GitHub's validate
# split and its `--print out_dir`, and the apply's `--print namespace` and
# `--print out_dir`; GitLab's validate split and `--print out_dir`, and
# `render-config`'s two `--print`s.
_SPLIT_COMMANDS = {"github": 1 + 4, "gitlab": 1 + 4, "both": 1 + 4 + 4}


@pytest.mark.parametrize("ci", sorted(_SPLIT_COMMANDS))
def test_no_split_command_names_the_out_dir_or_namespace(tmp_path, da_guard_env, ci):
    """Every `confd-split` the hook and the CI legs run takes the out-dir,
    namespace and name from `--render-config`, and the out-dir literal is in
    no hook or CI file at all (the apply stage reads it with `--print`)."""
    repo = tmp_path / "repo"
    proc = subprocess.run(
        [sys.executable, str(INIT), "--ci", ci, "--deploy", "kustomize",
         "--tenants", "t-one", "--rule-packs", "mariadb", "--non-interactive",
         "-o", str(repo)],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr[-800:]
    cmds = _split_commands(repo)
    assert len(cmds) == _SPLIT_COMMANDS[ci], cmds
    for cmd in cmds:
        assert "--render-config" in cmd, cmd
        assert "--namespace" not in cmd and "--out-dir" not in cmd and "--name " not in cmd, cmd
    for rel in (".pre-commit-config.da.yaml", _GH.as_posix(), ".gitlab-ci.d/dynamic-alerting.yml"):
        if (repo / rel).exists():
            assert _RENDERED not in (repo / rel).read_text(encoding="utf-8"), rel


def test_a_render_config_change_without_a_re_render_is_refused(kust_repo, dispatcher):
    """The comparison reads da-render.yaml: a namespace changed there alone
    differs from every committed shard's metadata.namespace."""
    cfg = kust_repo / _RENDER_CONFIG
    before = cfg.read_text(encoding="utf-8")
    after = before.replace("\nnamespace: monitoring\n", "\nnamespace: zz-moved-ns\n")
    assert after != before, before  # the edit landed: a no-op would pass vacuously
    cfg.write_text(after, encoding="utf-8")
    run = _validate(kust_repo, dispatcher)
    assert run.returncode == 1, run.stdout + run.stderr
    assert "zz-moved-ns" in run.stdout, run.stdout  # the diff shows the new namespace
    fix = subprocess.run([str(dispatcher / "da-tools"), "guard", "confd-split", "--config-dir",
                          "conf.d", "--render-config", _RENDER_CONFIG], cwd=str(kust_repo),
                         capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert fix.returncode == 0, fix.stderr
    assert _validate(kust_repo, dispatcher).returncode == 0


def test_gitlab_render_config_job_reports_the_namespace_and_out_dir(kust_repo, dispatcher):
    doc = _gitlab(kust_repo)
    job = doc["render-config"]
    assert job["artifacts"]["reports"]["dotenv"] == "da-render.env", job
    assert "render-config" in doc["apply"]["needs"], doc["apply"]
    assert "needs" not in doc["check-chart"], doc["check-chart"]  # takes earlier stages' reports
    (item,) = job["script"]
    run = _run_item(kust_repo, item, dispatcher, doc["variables"]["CONFIG_DIR"])
    assert run.returncode == 0, run.stdout + run.stderr
    env = (kust_repo / "da-render.env").read_text(encoding="utf-8")
    # Not MONITORING_NS: a dotenv report ranks below project, group and
    # pipeline variables, so a MONITORING_NS the user set there would win
    # over the file.
    assert env == f"DA_RENDER_NAMESPACE=monitoring\nDA_RENDERED_DIR={_RENDERED}\n", env


def _run_gitlab_env(repo: Path, item: str, **env: str) -> subprocess.CompletedProcess:
    full = dict(os.environ)
    full.pop("MONITORING_NS", None)
    full.update(env)
    bash = shutil.which("bash")
    assert bash
    return subprocess.run([bash, "-e", "-c", item], cwd=str(repo), capture_output=True,
                          text=True, encoding="utf-8", env=full, timeout=TIMEOUT_S)


@pytest.mark.parametrize("job", ["check-chart", "apply"])
def test_gitlab_refuses_a_leftover_monitoring_ns_that_disagrees(kust_repo, job):
    """The jobs that take the namespace from the dotenv refuse to start
    without it, and refuse a MONITORING_NS naming another namespace — an
    env:/variables: entry a hand migration left in the generated file, or a
    GitLab project, group or pipeline variable the user set (those outrank
    the dotenv report); one that agrees, or none, passes."""
    item = _gitlab(kust_repo)[job]["script"][0]
    assert "DA_RENDER_NAMESPACE" in item, item
    good = {"DA_RENDER_NAMESPACE": "monitoring", "DA_RENDERED_DIR": _RENDERED}
    assert _run_gitlab_env(kust_repo, item, **good).returncode == 0
    assert _run_gitlab_env(kust_repo, item, MONITORING_NS="monitoring", **good).returncode == 0
    bad = _run_gitlab_env(kust_repo, item, MONITORING_NS="zz-old-ns", **good)
    assert bad.returncode == 1, bad.stdout + bad.stderr
    assert "MONITORING_NS is set to zz-old-ns, but da-render.yaml names the namespace monitoring" in (
        bad.stderr), bad.stderr
    missing = _run_gitlab_env(kust_repo, item, DA_RENDERED_DIR=_RENDERED)
    assert missing.returncode == 1 and "DA_RENDER_NAMESPACE or DA_RENDERED_DIR is not set" in (
        missing.stderr), missing.stderr


def test_github_refuses_a_leftover_monitoring_ns_that_disagrees(kust_repo, tmp_path):
    """Only an `env:` MONITORING_NS reaches the step (one a hand migration
    left in the workflow file): GitHub's `vars.*` never enter the shell's
    environment, so they are not what this check sees."""
    bin_dir = _docker(tmp_path / "gh-bin")
    run = _gh_step(kust_repo, "apply", _GH_READ_STEP)
    proc, github_env = _run_gh(kust_repo, kust_repo, run, bin_dir, MONITORING_NS="zz-old-ns")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "::error::MONITORING_NS is set to zz-old-ns" in proc.stdout, proc.stdout
    assert github_env.read_text(encoding="utf-8") == ""
    same, _ = _run_gh(kust_repo, kust_repo, run, bin_dir, MONITORING_NS="monitoring")
    assert same.returncode == 0, same.stdout + same.stderr


# ── the out-dir is da-guard's fixed convention, said once in Python (#4570) ──
def test_init_s_out_dir_constant_is_the_one_da_guard_prints(tmp_path, da_guard_env):
    """da-render.yaml has no out_dir key: da-guard always writes the split to
    `renderOutDirRel` beside the file. init writes `rendered/`, lists it in
    the base and names it in its ledger from one constant, `_RENDERED_REL`;
    this holds that constant equal to what `--print out_dir` answers for the
    file init generated, relative to the file's directory — under an offset
    too. A changed constant on either side is red here."""
    sys.path.insert(0, str(INIT.parent))
    import _init_layout
    offset_root = tmp_path / "offset"
    offset_root.mkdir()
    subprocess.run(["git", "init", "-q", str(offset_root)], check=True, timeout=TIMEOUT_S)
    for repo in (tmp_path / "plain", offset_root / "alerting"):
        _init(repo)
        cfg = repo / _RENDER_CONFIG
        assert set(yaml.safe_load(cfg.read_text(encoding="utf-8"))) == {"namespace", "name", "custom_alert_rules"}, cfg
        printed = subprocess.run(
            [sys.executable, str(DISPATCH), "confd-split", "--render-config", str(cfg),
             "--print", "out_dir"],
            capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
        assert printed.returncode == 0, printed.stderr
        rel = Path(printed.stdout.strip()).relative_to(cfg.parent).as_posix()
        assert rel == _init_layout._RENDERED_REL, (rel, _init_layout._RENDERED_REL)
        assert (cfg.parent / rel / "configmaps.yaml").is_file()  # init wrote it there


# ── apply: every object under `-n`, after a full dry run (#4570) ───────────
# `kubectl` and `kustomize` on PATH as stand-ins, modelling only what the
# guarantee relies on of the real ones. `kubectl kustomize` / `kustomize
# build` print a given manifest stream. `kubectl apply`: a real apply is
# recorded with its arguments (so whether it had `-n`) — before the
# namespace refusal, because whether a real kubectl applies some objects
# before refusing a later one is not modelled: a test that wants "nothing
# applied" needs the run to stop before any real apply. Then, with `-n NS`,
# any object whose own `metadata.namespace` is not NS is refused as kubectl
# refuses it (non-zero).
_KUBE_SHIM = r"""
import os, sys, yaml
args = sys.argv[1:]
stream = open(os.environ["KUBE_SHIM_MANIFESTS"], encoding="utf-8").read()
if args[:1] in (["kustomize"], ["build"]):
    sys.stdout.write(stream)
elif args[:1] == ["apply"]:
    if "--dry-run=server" not in args:
        with open(os.environ["KUBE_SHIM_LOG"], "a", encoding="utf-8") as log:
            log.write("applied " + " ".join(args) + "\n")
    ns = args[args.index("-n") + 1] if "-n" in args else None
    for d in (d for d in yaml.safe_load_all(stream) if d):
        own = d["metadata"].get("namespace")
        if ns is not None and own and own != ns:
            sys.exit(f'error: the namespace from the provided object "{own}" does not match '
                     f'the namespace "{ns}". You must pass \'--namespace={own}\' to perform this operation.')
else:
    sys.exit("kube shim: unmodelled " + " ".join(args))
"""


def _kube(bin_dir: Path) -> Path:
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "kube_shim.py").write_text(_KUBE_SHIM, encoding="utf-8")
    for tool in ("kubectl", "kustomize"):
        p = bin_dir / tool
        p.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{bin_dir / "kube_shim.py"}" "$@"\n',
                     encoding="utf-8")
        p.chmod(0o755)
    return bin_dir


def _shards(repo: Path) -> str:
    return (repo / _RENDERED / "configmaps.yaml").read_text(encoding="utf-8")


def _apply_shards(repo: Path, tmp_path: Path, ci: str, manifests: str, **env_over: str
                  ) -> tuple[subprocess.CompletedProcess, str]:
    """Run the step that applies the shards — GitHub's `Apply the shards`
    step under `bash -e` (GitHub's default shell), GitLab's `apply-shards`
    job (its items in one POSIX sh, as the kubectl image runs them) — on
    *manifests*; returns the run and the record of real applies."""
    bin_dir = _kube(tmp_path / f"kube-{ci}")
    (bin_dir / "manifests.yaml").write_text(manifests, encoding="utf-8")
    log = bin_dir / "applied.log"
    log.write_text("", encoding="utf-8")
    env = dict(os.environ)
    env.pop("MONITORING_NS", None)
    env.update(PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
               KUBE_SHIM_MANIFESTS=str(bin_dir / "manifests.yaml"), KUBE_SHIM_LOG=str(log),
               DA_RENDER_NAMESPACE="monitoring")
    env.update(env_over)
    if ci == "github":
        body = _gh_step(repo, "apply", "Apply the shards")
        argv = [shutil.which("bash"), "-e", "-c", body]
    else:
        body = "\n".join(_gitlab(repo)["apply-shards"]["script"])
        argv = ["/bin/sh", "-e", "-c", body]
    proc = subprocess.run(argv, cwd=str(repo), capture_output=True, text=True,
                          encoding="utf-8", env=env, timeout=TIMEOUT_S)
    return proc, log.read_text(encoding="utf-8")


@pytest.mark.parametrize("ci", ["github", "gitlab"])
def test_apply_ships_shards_whose_namespace_is_the_render_config_s(kust_repo, tmp_path, ci):
    """Every object in the namespace da-render.yaml names: the dry run passes
    and the real apply runs once, with `-n`."""
    proc, applied = _apply_shards(kust_repo, tmp_path, ci, _shards(kust_repo))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert applied.count("applied apply") == 1, applied
    assert " -n monitoring " in applied, applied


@pytest.mark.parametrize("ci", ["github", "gitlab"])
def test_apply_refuses_a_shard_in_another_namespace(kust_repo, tmp_path, ci):
    """A shard whose namespace was rewritten (an overlay `namespace:`, say):
    kubectl refuses it against `-n` in the dry run, so the step stops before
    any real apply."""
    moved = _shards(kust_repo).replace("namespace: monitoring", "namespace: zz-elsewhere")
    assert moved != _shards(kust_repo)
    proc, applied = _apply_shards(kust_repo, tmp_path, ci, moved)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert 'the namespace from the provided object "zz-elsewhere" does not match' in proc.stderr
    assert applied == "", applied  # no real apply was even started


def test_gitlab_apply_shards_needs_the_namespace_only(kust_repo, tmp_path):
    """apply-shards reads only DA_RENDER_NAMESPACE from render-config's
    report (the `-n`): without it the job refuses before kubectl runs;
    without DA_RENDERED_DIR it does not care."""
    assert "render-config" in _gitlab(kust_repo)["apply-shards"]["needs"]
    proc, applied = _apply_shards(kust_repo, tmp_path, "gitlab", _shards(kust_repo),
                                  DA_RENDER_NAMESPACE="")
    assert proc.returncode == 1 and "DA_RENDER_NAMESPACE is not set" in proc.stderr, proc.stderr
    assert applied == "", applied
    proc, applied = _apply_shards(kust_repo, tmp_path, "gitlab", _shards(kust_repo),
                                  DA_RENDERED_DIR="")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_an_image_without_render_config_is_red_and_named(kust_repo, tmp_path):
    bin_dir = tmp_path / "old-bin"
    _shim(bin_dir, "echo 'flag provided but not defined: -render-config' >&2\nexit 2\n")
    doc = _gitlab(kust_repo)
    for item in (_validate_split_item(doc), doc["render-config"]["script"][0]):
        run = _run_item(kust_repo, item, bin_dir, doc["variables"]["CONFIG_DIR"])
        assert run.returncode == 1, run.stdout + run.stderr
        assert "example/da-tools:old) is too old for this repository" in run.stderr, run.stderr


def test_helm_mode_writes_no_render_config(tmp_path, da_guard_env):
    """Kustomize only: helm keeps MONITORING_NS in the pipeline and writes no
    da-render.yaml (its output is otherwise unchanged by #4570)."""
    out = tmp_path / "helm"
    proc = subprocess.run(
        [sys.executable, str(INIT), "--ci", "both", "--deploy", "helm",
         "--tenants", "t-one", "--rule-packs", "mariadb", "--non-interactive",
         "--namespace", _SSOT_NS, "-o", str(out)],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr[-800:]
    files = _generated(out)
    assert _RENDER_CONFIG not in files
    assert not any(_RENDER_CONFIG in text or "render-config" in text for text in files.values())
    assert yaml.safe_load(files[_GH.as_posix()])["env"]["MONITORING_NS"] == _SSOT_NS
    assert _gitlab(out)["variables"]["MONITORING_NS"] == _SSOT_NS


def _mentions_rules(files: "dict[str, str]") -> "set[str]":
    return {rel for rel, text in files.items()
            if "custom-alert-rules" in rel or "custom-alert-rules" in text
            or "--custom-alert-rules" in text}


@pytest.mark.parametrize("deploy", ["kustomize", "helm"])
def test_custom_alert_rules_none_ships_no_rules(tmp_path, da_guard_env, dispatcher, deploy):
    """#5097 `--custom-alert-rules none`: no pipeline writes, compares or
    applies the rules. A re-run turning it off removes the file init wrote."""
    out = tmp_path / "repo"
    _init(out, "--deploy", deploy)
    assert _mentions_rules(_generated(out)) - {"kustomize/base/README.md"}
    _init(out, "--deploy", deploy, "--custom-alert-rules", "none", "--force")
    assert not _mentions_rules(_generated(out)) - {"kustomize/base/README.md"}
    if deploy == "kustomize":
        assert set(_files(out / _RENDERED)) == {"configmaps.yaml", "values.yaml"}
        proc = _validate(out, dispatcher)
        assert proc.returncode == 0, proc.stdout + proc.stderr


def test_init_says_which_custom_alert_gets_no_rule(tmp_path, da_guard_env):
    """An entry the exporter rejects costs only its own rule; init passes
    da-guard's warning on instead of dropping it."""
    out = tmp_path / "repo"
    (out / "conf.d").mkdir(parents=True)
    (out / "conf.d" / "t-two.yaml").write_text(
        "tenants:\n  t-two:\n    _custom_alerts:\n"
        "      - {name: bad, recipe: no_such_recipe}\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(INIT), "--ci", "both", "--deploy", "kustomize",
         "--tenants", "t-one", "--rule-packs", "mariadb", "--non-interactive", "-o", str(out)],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr[-800:]
    assert 't-two' in proc.stderr and "no rule is written" in proc.stderr, proc.stderr


# ── 3. the pre-commit hook re-renders with the README's arguments ──────────
def _hook(repo: Path) -> dict:
    cfg = yaml.safe_load((repo / ".pre-commit-config.da.yaml").read_text(encoding="utf-8"))
    hooks = [h for r in cfg["repos"] for h in r["hooks"] if h["id"] == "da-render-shards"]
    assert len(hooks) == 1, hooks
    return hooks[0]


def test_the_hook_runs_the_readme_command(kust_repo):
    hook = _hook(kust_repo)
    entry = shlex.split(hook["entry"])
    # pre-commit mounts the repo root at /src for a docker_image hook.
    hook_args = [a.removeprefix("/src/") for a in entry[1:]]
    readme = (kust_repo / "kustomize/base/README.md").read_text(encoding="utf-8")
    lines = [shlex.split(line) for line in readme.splitlines()
             if line.startswith("da-tools guard confd-split ")]
    assert len(lines) == 1, lines
    assert hook_args == lines[0][1:], (hook_args, lines[0])
    assert hook["pass_filenames"] is False


def _run_hook_selection(repo: Path, hook: dict, tmp_path: Path) -> bool:
    """Run real pre-commit on a commit that only DELETES a conf.d file, with a
    hook that keeps *hook*'s selection keys but whose entry just leaves a
    marker. True when pre-commit ran it."""
    git = ["git", "-C", str(repo), "-c", "user.email=t@example.invalid",
           "-c", "user.name=t", "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*git[:3], "init", "-q"], check=True, timeout=TIMEOUT_S)
    subprocess.run([*git, "add", "-A"], check=True, timeout=TIMEOUT_S)
    subprocess.run([*git, "commit", "-qm", "init"], check=True, timeout=TIMEOUT_S)
    subprocess.run([*git, "rm", "-q", "conf.d/t-one.yaml"], check=True, timeout=TIMEOUT_S)
    marker = tmp_path / "hook-ran"
    probe = {k: v for k, v in hook.items() if k not in ("entry", "language")}
    probe.update(entry=f"touch {marker}", language="system")
    cfg = tmp_path / "probe-pre-commit.yaml"
    cfg.write_text(yaml.safe_dump({"repos": [{"repo": "local", "hooks": [probe]}]}),
                   encoding="utf-8")
    proc = subprocess.run(["pre-commit", "run", "--config", str(cfg)], cwd=repo,
                          capture_output=True, text=True, encoding="utf-8",
                          timeout=TIMEOUT_S, env={**os.environ,
                                                  "PRE_COMMIT_HOME": str(tmp_path / "pc-home")})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return marker.exists()


@pytest.mark.skipif(shutil.which("pre-commit") is None, reason="pre-commit not installed")
def test_the_hook_runs_on_a_commit_that_only_deletes_a_conf_d_file(kust_repo, tmp_path):
    """pre-commit selects staged files with --diff-filter=ACMRTUXB, so a
    deletion matches no `files:` filter; `rendered/` would keep shipping the
    deleted tenant until CI refuses it."""
    assert _run_hook_selection(kust_repo, _hook(kust_repo), tmp_path)


@pytest.mark.skipif(shutil.which("pre-commit") is None, reason="pre-commit not installed")
def test_a_files_filter_would_miss_that_commit(kust_repo, tmp_path):
    """Control: the same probe with a conf.d `files:` filter in place of
    `always_run` is skipped — the selection, not the probe, is what fires."""
    hook = {k: v for k, v in _hook(kust_repo).items() if k != "always_run"}
    hook["files"] = r"^conf\.d/.*\.ya?ml$"
    assert not _run_hook_selection(kust_repo, hook, tmp_path)


def test_the_hook_is_offered_only_for_kustomize(tmp_path, da_guard_env):
    out = tmp_path / "helm"
    proc = subprocess.run(
        [sys.executable, str(INIT), "--ci", "github", "--deploy", "helm",
         "--tenants", "t-one", "--rule-packs", "mariadb", "--non-interactive",
         "-o", str(out)],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr[-800:]
    assert "da-render-shards" not in (out / ".pre-commit-config.da.yaml").read_text(
        encoding="utf-8")


# ── init refuses a namespace Kubernetes would refuse (#4570) ───────────────
@pytest.mark.parametrize("deploy", ["kustomize", "helm"])
@pytest.mark.parametrize("namespace", ["Obs", "my_obs", "-obs", "obs-", "", "a" * 64])
def test_init_refuses_a_namespace_that_is_no_dns_1123_label(tmp_path, da_guard_env, deploy, namespace):
    """Refused before anything is written, rc 2, naming the value — not
    written into da-render.yaml (or the pipelines) to fail later."""
    out = tmp_path / "repo"
    proc = subprocess.run(
        [sys.executable, str(INIT), "--ci", "both", "--deploy", deploy,
         "--tenants", "t-one", "--rule-packs", "mariadb", "--non-interactive",
         f"--namespace={namespace}", "-o", str(out)],  # `=`: argparse reads `-obs` as a flag
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert f"--namespace {namespace!r}" in proc.stderr, proc.stderr
    assert not out.exists() or not any(out.iterdir()), sorted(out.rglob("*"))


@pytest.mark.parametrize("namespace", ["obs", "o", "0bs-1", "a" * 63])
def test_init_takes_a_dns_1123_label_namespace(tmp_path, da_guard_env, namespace):
    out = tmp_path / "repo"
    _init(out, "--namespace", namespace)
    assert yaml.safe_load((out / _RENDER_CONFIG).read_text(encoding="utf-8"))["namespace"] == namespace


# ── #4570: line endings do not change the split ─────────────────────────

_GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True,
                          text=True, encoding="utf-8", timeout=TIMEOUT_S, env=_GIT_ENV).stdout


def _split_here(repo: Path) -> None:
    """The pre-commit hook's split: the working tree's conf.d."""
    subprocess.run([os.environ["DA_GUARD_BINARY"], "confd-split", "--config-dir", str(repo / "conf.d"),
                    "--render-config", str(repo / _RENDER_CONFIG)],
                   capture_output=True, check=True, timeout=TIMEOUT_S)


def _sh_item(repo: Path, item: str, bin_dir: Path, config_dir: str) -> subprocess.CompletedProcess:
    """A GitLab `script:` item under the POSIX `sh -e` on PATH (dash on
    ubuntu; the da-tools image runs it in busybox's, not bash), else bash
    where no `sh` is on PATH."""
    sh = shutil.which("sh") or shutil.which("bash")
    assert sh
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
               CONFIG_DIR=config_dir, DA_TOOLS_IMAGE="example/da-tools:old")
    return subprocess.run([sh, "-e", "-c", item], cwd=str(repo), capture_output=True,
                          text=True, encoding="utf-8", env=env, timeout=TIMEOUT_S)


def _ci_compare(repo: Path, tmp_path: Path, dispatcher: Path, tag: str
                ) -> list[subprocess.CompletedProcess]:
    """The generated validate comparison, run from *repo*: GitHub's step
    and GitLab's item."""
    gh, _ = _run_gh(repo, repo, _gh_step(repo, "validate", _GH_SPLIT_STEP),
                    _docker(tmp_path / f"gh-bin-{tag}"))
    doc = _gitlab(repo)
    gl = _sh_item(repo, _validate_split_item(doc), dispatcher, doc["variables"]["CONFIG_DIR"])
    return [gh, gl]


@pytest.mark.parametrize("checkout", ["autocrlf", "eol-crlf"])
def test_a_crlf_conf_d_resplits_to_the_committed_split(tmp_path, da_guard_env, dispatcher, checkout):
    """#4570: the repository init made needs no .gitattributes, and a CRLF
    checkout of it passes the generated CI comparison, GitHub's and GitLab's:
    a `core.autocrlf=true` clone, or any clone of a repository with
    `* text=auto eol=crlf`, holds conf.d and the committed `rendered/` with
    CRLF; confd-split reads CRLF as LF and the comparison drops the
    committed side's CRs. Still red on a conf.d change without a re-render.
    The hook's split of a working tree saved with CRLF is the committed
    `rendered/`, byte for byte."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "core.autocrlf", "false")
    _init(repo)
    assert not list(repo.rglob(".gitattributes"))
    clone_config = ["core.autocrlf=true"]
    if checkout == "eol-crlf":
        (repo / ".gitattributes").write_text("* text=auto eol=crlf\n", encoding="utf-8")
        clone_config = ["core.autocrlf=false"]
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    rendered = _files(repo / _RENDERED)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", *(a for c in clone_config for a in ("--config", c)),
                    str(repo), str(clone)],
                   capture_output=True, check=True, timeout=TIMEOUT_S, env=_GIT_ENV)
    # The case at hand: both sides of the comparison are CRLF in the checkout.
    assert b"\r\n" in (clone / "conf.d" / "t-one.yaml").read_bytes()
    for name, body in _files(clone / _RENDERED).items():
        assert b"\r\n" in body, name
    for proc in _ci_compare(clone, tmp_path, dispatcher, "green"):
        assert proc.returncode == 0, proc.stdout + proc.stderr
    # Red is still red, and says why, with the committed path in the diff.
    (clone / "conf.d" / "t-two.yaml").write_bytes(b"tenants:\r\n  t-two: {}\r\n")
    for proc in _ci_compare(clone, tmp_path, dispatcher, "red"):
        assert proc.returncode == 1, proc.stdout + proc.stderr
        out = proc.stdout + proc.stderr
        assert f"{_RENDERED} is not the split of conf.d" in out, out
        assert f"--- {_RENDERED}/configmaps.yaml" in out, out
    # The hook: the working tree's conf.d saved with CRLF splits to what is
    # committed.
    confd = sorted(p for p in (repo / "conf.d").rglob("*.yaml") if p.is_file())
    assert confd
    for p in confd:
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    _split_here(repo)
    assert _files(repo / _RENDERED) == rendered


def test_the_comparison_reads_files_on_one_side_only(kust_repo, tmp_path, dispatcher):
    """The comparison spans every file under the out-dir: a file only the
    commit has, or a committed shard missing, is red."""
    extra = kust_repo / _RENDERED / "stale.yaml"
    extra.write_text("x: 1\n", encoding="utf-8")
    for proc in _ci_compare(kust_repo, tmp_path, dispatcher, "extra"):
        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert "stale.yaml" in proc.stdout + proc.stderr
    extra.unlink()
    (kust_repo / _RENDERED / "values.yaml").unlink()
    for proc in _ci_compare(kust_repo, tmp_path, dispatcher, "missing"):
        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert "values.yaml" in proc.stdout + proc.stderr


@pytest.mark.parametrize("name", ["values.yaml.lf", "configmaps.yaml.lf", ".lf"])
def test_a_committed_file_named_like_the_rewrite_s_temporary_is_still_compared(
        kust_repo, tmp_path, dispatcher, name):
    """The CR-dropping rewrite names no file of the compared tree: an extra
    committed file called `<shard>.lf` (what a rewrite via "$f.lf" would
    overwrite and move away) is still a file only the commit has — red."""
    extra = kust_repo / _RENDERED / name
    extra.write_text("x: 1\n", encoding="utf-8")
    for proc in _ci_compare(kust_repo, tmp_path, dispatcher, name):
        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert name in proc.stdout + proc.stderr


def test_a_cr_inside_a_committed_line_is_a_difference(kust_repo, tmp_path, dispatcher):
    """Only the CR that ends a line is ignored: YAML reads a lone CR as a
    line break, so a committed shard with one inside a line of a value is
    still valid YAML that ships content conf.d does not have — and the
    comparison is red."""
    shards = kust_repo / _RENDERED / "configmaps.yaml"
    body = shards.read_bytes()
    # A content line of a block scalar value with a run of spaces inside it
    # at least as wide as its indent: a CR before that run makes the rest a
    # line of its own — still valid YAML, one line more — and dropping every
    # CR (what the comparison must not do) gives back the committed bytes.
    lines = body.split(b"\n")
    for i, line in enumerate(lines):
        indent = len(line) - len(line.lstrip(b" "))
        at = line.find(b" " * indent, indent + 1) if indent >= 4 else -1
        if at > indent and line[at - 1:at] != b" ":
            break
    else:
        raise AssertionError("no content line with an inner run of spaces")
    lines[i] = line[:at] + b"\r" + line[at:]
    tampered = b"\n".join(lines)
    assert tampered.replace(b"\r", b"") == body
    before = [d for d in yaml.safe_load_all(body) if d]
    after = [d for d in yaml.safe_load_all(tampered) if d]
    assert [d["metadata"]["name"] for d in after] == [d["metadata"]["name"] for d in before]
    assert [d.get("data") for d in after] != [d.get("data") for d in before]
    shards.write_bytes(tampered)
    for proc in _ci_compare(kust_repo, tmp_path, dispatcher, "lone-cr"):
        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert "configmaps.yaml" in proc.stdout + proc.stderr


@pytest.mark.parametrize("case", ["green", "red", "split-fails"])
def test_the_comparison_leaves_no_temporary_directory(kust_repo, tmp_path, dispatcher,
                                                      monkeypatch, case):
    """The copies the check makes go on exit, whichever way it ends: green,
    red on a difference, or stopped earlier by a split that fails."""
    tmp = tmp_path / "tmpdir"
    tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(tmp))
    if case == "red":
        (kust_repo / _RENDERED / "values.yaml").write_text("x: 1\n", encoding="utf-8")
    elif case == "split-fails":
        (kust_repo / "conf.d" / "t-one.yaml").write_text("tenants: [\n", encoding="utf-8")
    want = {"green": {0}, "red": {1}, "split-fails": {1, 2}}[case]
    for proc in _ci_compare(kust_repo, tmp_path, dispatcher, case):
        assert proc.returncode in want, proc.stdout + proc.stderr
    assert list(tmp.iterdir()) == []
