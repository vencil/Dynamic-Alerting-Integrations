#!/usr/bin/env python3
"""The generated pipeline refuses a conf.d the kustomize ConfigMap cannot
carry (#4266).

`da-tools init --deploy kustomize` refuses a nested conf.d when it runs, but
the base it writes lists `configMapGenerator.files` explicitly and flat. A
tenant added LATER in `conf.d/team/` passes `validate-config`, gets routes
from `generate-routes`, and never becomes a ConfigMap key — routes with no
thresholds. So the validate job (GitHub) / `validate-config` job (GitLab)
carries one more step, `gitops-check local --flat`, whose judgement is the
assemblies' own (`_lib_confd.refuse_nested_deploy`); `apply` runs only after
validate.

⛔ The behavioural half EXECUTES the generated shell, with `docker` /
`da-tools` replaced by a stub that runs this checkout's da-tools entrypoint
(the `-v <host>:/data/conf.d` mount rewritten to the host path): "the step is
in the file" is not "the step goes red on a nested tenant".
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

_TESTS_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _TESTS_DIR.parent
# Literal path string on purpose: verify_diff's text_map registers this guard
# against the generator by scanning for it.
_INIT_PROJECT = _REPO_ROOT / "scripts/tools/ops/init_project.py"
_ENTRYPOINT = _REPO_ROOT / "components" / "da-tools" / "app" / "entrypoint.py"
sys.path.insert(0, str(_REPO_ROOT / "scripts" / "tools" / "ops"))

import init_project as ip  # noqa: E402

_GH_WORKFLOW = Path(".github") / "workflows" / "dynamic-alerting.yaml"
_GL_PIPELINE = Path(".gitlab-ci.d") / "dynamic-alerting.yml"
_GH_STEP = ("Refuse config files in conf.d subdirectories "
            "(the kustomize ConfigMap is flat)")
_GL_LINE = 'da-tools gitops-check local --dir "$CONFIG_DIR" --flat'
_TOO_OLD = "is too old for this check: its gitops-check has no --flat"
_SAYS = "threshold-exporter reads in subdirectories: team/db-x.yaml"
_TENANT = 'tenants:\n  db-x:\n    mysql_connections: "5"\n'

_BASH = shutil.which("bash")
_SH = shutil.which("busybox") or shutil.which("dash")


def _generate(root: Path, deploy: str) -> Path:
    ip.run_init(
        {
            "ci": "both",
            "deploy": deploy,
            "rule_packs": ["mariadb"],
            "tenants": ["db-a"],
            "namespace": "monitoring",
            "da_tools_image": ip.DA_TOOLS_IMAGE,
        },
        str(root),
    )
    return root


@pytest.fixture
def kustomize(tmp_path) -> Path:
    return _generate(tmp_path / "repo", "kustomize")


def _workflow(root: Path) -> dict:
    return yaml.safe_load((root / _GH_WORKFLOW).read_text(encoding="utf-8"))


def _gitlab(root: Path) -> dict:
    return yaml.safe_load((root / _GL_PIPELINE).read_text(encoding="utf-8"))


def _gl_item(gl: dict) -> str:
    """The one `validate-config` script item that runs the flat check."""
    items = [i for i in gl["validate-config"]["script"] if _GL_LINE in i]
    assert len(items) == 1, gl["validate-config"]["script"]
    return items[0]


def _gh_step(wf: dict) -> dict:
    steps = [s for s in wf["jobs"]["validate"]["steps"] if s.get("name") == _GH_STEP]
    assert len(steps) == 1, [s.get("name") for s in wf["jobs"]["validate"]["steps"]]
    return steps[0]


# ── text: where the step sits ─────────────────────────────────────────────


def test_kustomize_validate_carries_the_step_before_apply(kustomize) -> None:
    wf = _workflow(kustomize)
    names = [s.get("name") for s in wf["jobs"]["validate"]["steps"]]
    assert names.index(_GH_STEP) > names.index(
        "Validate config (schema + routing + policy)"), names
    assert "--flat" in _gh_step(wf)["run"]
    # The step only gates what runs after validate.
    assert wf["jobs"]["apply"]["needs"] == ["validate"]
    gl = _gitlab(kustomize)
    _gl_item(gl)
    assert gl["validate-config"]["stage"] == "validate"
    assert gl["stages"].index("validate") < gl["stages"].index("apply")


def test_helm_carries_no_flat_step(tmp_path) -> None:
    """誤紅對照組: helm's values are not the kustomize base's flat list."""
    root = _generate(tmp_path / "repo", "helm")
    names = [s.get("name") for s in _workflow(root)["jobs"]["validate"]["steps"]]
    assert _GH_STEP not in names, names
    assert not any(_GL_LINE in i for i in _gitlab(root)["validate-config"]["script"])


# ── behaviour: run the generated shell ────────────────────────────────────


def _docker_stub(bin_dir: Path) -> None:
    """`docker run --rm -v <host>:<ctr>[:ro] <image> <cmd...>` → this
    checkout's entrypoint, `<ctr>` rewritten to `<host>` in the arguments."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "docker"
    stub.write_text(
        f"#!{sys.executable}\n"
        "import os, subprocess, sys\n"
        "a = sys.argv[2:]  # drop 'run'\n"
        "mounts, i = {}, 0\n"
        "while a[i].startswith('-'):\n"
        "    if a[i] == '-v':\n"
        "        host, ctr = a[i + 1].split(':')[:2]\n"
        "        mounts[ctr] = os.path.abspath(host)\n"
        "        i += 2\n"
        "    else:\n"
        "        i += 1\n"
        "cmd = [mounts.get(x, x) for x in a[i + 1:]]  # drop the image\n"
        f"sys.exit(subprocess.call([sys.executable, {str(_ENTRYPOINT)!r}, *cmd]))\n",
        encoding="utf-8", newline="\n")
    stub.chmod(0o755)


def _da_tools_stub(bin_dir: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "da-tools"
    stub.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(_ENTRYPOINT))} \"$@\"\n",
        encoding="utf-8", newline="\n")
    stub.chmod(0o755)


_EXPR = re.compile(r"\$\{\{\s*([^}]+?)\s*\}\}")


def _fixed_stub(bin_dir: Path, name: str, rc: int, err: str) -> None:
    """A `docker` / `da-tools` that writes *err* to stderr and exits *rc*,
    whatever it is asked: an image whose answer is fixed."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / name
    stub.write_text(
        f"#!{sys.executable}\nimport sys\nsys.stderr.write({err!r})\nsys.exit({rc})\n",
        encoding="utf-8", newline="\n")
    stub.chmod(0o755)


def _run_github(root: Path, tmp: Path, stub=None) -> subprocess.CompletedProcess:
    wf = _workflow(root)

    def repl(m: "re.Match[str]") -> str:
        expr = m.group(1)
        if expr == "github.workspace":
            return "."
        if expr.startswith("env.") and expr[4:] in wf["env"]:
            return str(wf["env"][expr[4:]])
        raise AssertionError(f"no stand-in for ${{{{ {expr} }}}}")

    script = tmp / "step.sh"
    script.write_text(_EXPR.sub(repl, _gh_step(wf)["run"]),
                      encoding="utf-8", newline="\n")
    if stub is None:
        _docker_stub(tmp / "bin")
    else:
        _fixed_stub(tmp / "bin", "docker", *stub)
    return subprocess.run(
        [_BASH, "-e", str(script)], cwd=root,
        env={**os.environ, "PATH": f"{tmp / 'bin'}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True, encoding="utf-8", errors="replace", timeout=120)


def _run_gitlab(root: Path, tmp: Path, stub=None) -> subprocess.CompletedProcess:
    gl = _gitlab(root)
    script = tmp / "job.sh"
    script.write_text(_gl_item(gl), encoding="utf-8", newline="\n")
    if stub is None:
        _da_tools_stub(tmp / "bin")
    else:
        _fixed_stub(tmp / "bin", "da-tools", *stub)
    shell = [_SH, "sh"] if Path(_SH).name == "busybox" else [_SH]
    return subprocess.run(
        [*shell, "-e", str(script)], cwd=root,
        env={**os.environ, "PATH": f"{tmp / 'bin'}{os.pathsep}{os.environ['PATH']}",
             "CONFIG_DIR": str(gl["variables"]["CONFIG_DIR"])},
        capture_output=True, encoding="utf-8", errors="replace", timeout=120)


_RUNNERS = [
    pytest.param(_run_github, id="github",
                 marks=pytest.mark.skipif(_BASH is None, reason="bash not on PATH")),
    pytest.param(_run_gitlab, id="gitlab",
                 marks=pytest.mark.skipif(_SH is None,
                                          reason="neither busybox nor dash on PATH")),
]


@pytest.mark.parametrize("run", _RUNNERS)
def test_a_tenant_added_later_in_a_subdirectory_fails_the_step(
        kustomize, tmp_path, run) -> None:
    """The gap init's own refusal cannot close: the subdirectory tenant is
    added after init ran."""
    (kustomize / "conf.d" / "team").mkdir()
    (kustomize / "conf.d" / "team" / "db-x.yaml").write_text(_TENANT, encoding="utf-8")
    proc = run(kustomize, tmp_path)
    assert proc.returncode == 1, (proc.returncode, proc.stdout, proc.stderr)
    assert _SAYS in proc.stdout + proc.stderr, proc.stdout + proc.stderr


@pytest.mark.parametrize("run", _RUNNERS)
def test_a_subdirectory_defaults_alone_fails_the_step(kustomize, tmp_path, run) -> None:
    (kustomize / "conf.d" / "team").mkdir()
    (kustomize / "conf.d" / "team" / "_defaults.yaml").write_text(
        "defaults:\n  mysql_connections: 70\n", encoding="utf-8")
    proc = run(kustomize, tmp_path)
    assert proc.returncode == 1, (proc.returncode, proc.stdout, proc.stderr)
    assert "team/_defaults.yaml" in proc.stdout + proc.stderr


@pytest.mark.parametrize("run", _RUNNERS)
def test_the_generated_tree_passes_the_step(kustomize, tmp_path, run) -> None:
    """必響對照組: init's own flat tree, and a `.`-directory beside it (the
    exporter's walk never enters it)."""
    (kustomize / "conf.d" / ".draft").mkdir()
    (kustomize / "conf.d" / ".draft" / "db-x.yaml").write_text(_TENANT, encoding="utf-8")
    proc = run(kustomize, tmp_path)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    assert "subdirectories" not in proc.stdout + proc.stderr


def test_the_kustomize_readme_says_conf_d_stays_flat(kustomize) -> None:
    """The customer reads why the validate job went red where the base lives."""
    text = (kustomize / "kustomize" / "base" / "README.md").read_text(encoding="utf-8")
    assert "`conf.d/` has to stay flat" in text
    assert "gitops-check local --dir conf.d --flat" in text


# ── an image older than `--flat` (#4266, owner ruling on #4453) ───────────
# `init` pins the da-tools release it ships with; a pipeline generated ahead
# of that release, or an image pinned back by hand, runs a gitops-check with
# no `--flat`. Fail-closed with one line saying what to do — never a skip.

_ARGPARSE_REFUSAL = (2, "usage: da-tools gitops-check [-h] {local} ...\n"
                        "da-tools gitops-check: error: unrecognized arguments: --flat\n")


@pytest.mark.parametrize("run", _RUNNERS)
def test_an_image_without_flat_fails_and_says_to_upgrade(kustomize, tmp_path, run) -> None:
    proc = run(kustomize, tmp_path, _ARGPARSE_REFUSAL)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, (proc.returncode, out)
    assert _TOO_OLD in out and "includes issue 4266" in out, out
    # The tool's own words stay in the log beside the explanation.
    assert "unrecognized arguments: --flat" in out, out


@pytest.mark.parametrize("run", _RUNNERS)
@pytest.mark.parametrize("stub", [
    (1, "gitops-check: conf.d has 1 file(s) threshold-exporter reads in "
        "subdirectories: team/db-x.yaml.\n"),
    (2, "ERROR: cannot read conf.d through `da-guard parse-tree`: boom\n"),
    (3, "something else\n"),
], ids=["refused-1", "other-2", "other-3"])
def test_any_other_exit_passes_through_unchanged(kustomize, tmp_path, run, stub) -> None:
    """Only argparse's refusal of `--flat` is re-worded: every other exit —
    a rc 2 for another reason included — keeps its code and its words."""
    proc = run(kustomize, tmp_path, stub)
    out = proc.stdout + proc.stderr
    assert proc.returncode == stub[0], (proc.returncode, out)
    assert stub[1] in proc.stderr, out
    assert _TOO_OLD not in out, out
