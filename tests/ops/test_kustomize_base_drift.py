"""The kustomize base `da-tools init --deploy kustomize` writes cannot drift
from conf.d unnoticed (#4266).

`configMapGenerator.files` is the list init wrote when it ran, and kustomize
does not glob: a conf.d file added later — at the top or in a subdirectory —
gets Alertmanager routes from the route generator, which reads the whole
tree, and no thresholds, because it is not in the ConfigMap. The generated
pipelines therefore run `da-tools gitops-check local --dir <conf.d>
--kustomize-base <base>` in their validate stage, before apply; it fails
(exit 1) naming every conf.d file the list lacks, every listed key with no
file, and a missing or stray encoding marker.

The end-to-end tests read the command out of the generated pipeline and run
it as the pipeline would, so dropping the step (or neutering the check)
turns them red.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
INIT = REPO / "scripts" / "tools" / "ops" / "init_project.py"
CHECK = REPO / "scripts" / "tools" / "ops" / "gitops_check.py"
TIMEOUT_S = 300

_GL = Path(".gitlab-ci.d") / "dynamic-alerting.yml"
_GH = Path(".github") / "workflows" / "dynamic-alerting.yaml"
_STEP = re.compile(r"da-tools gitops-check local --dir \"\$CONFIG_DIR\" --kustomize-base (\S+)")


def _init(out: Path, deploy: str = "kustomize", nested: bool = True) -> None:
    if nested:
        p = out / "conf.d" / "team" / "t-deep.yaml"
        p.parent.mkdir(parents=True)
        p.write_text("tenants:\n  t-deep: {}\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(INIT), "--ci", "both", "--deploy", deploy,
         "--tenants", "t-one", "--rule-packs", "mariadb", "--non-interactive",
         "-o", str(out)],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr[-800:]


def _gitlab_step(out: Path) -> tuple[str, str]:
    """(CONFIG_DIR, --kustomize-base) of the drift step the GitLab pipeline
    runs, read from the generated file."""
    doc = yaml.safe_load((out / _GL).read_text(encoding="utf-8"))
    config_dir = doc["variables"]["CONFIG_DIR"]
    hits = [m.group(1) for job in doc.values() if isinstance(job, dict)
            for line in job.get("script") or [] for m in _STEP.finditer(str(line))]
    assert len(hits) == 1, f"expected one kustomize drift step in the GitLab pipeline, got {hits}"
    return config_dir, shlex.split(hits[0])[0]


def _run_step(cwd: Path, config_dir: str, base: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CHECK), "local", "--dir", config_dir, "--kustomize-base", base],
        cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
        env=dict(os.environ), timeout=TIMEOUT_S)


@pytest.fixture
def da_tools_env(da_guard_env, da_crdecode_binary, monkeypatch):
    monkeypatch.setenv("DA_CRDECODE_BINARY", da_crdecode_binary)


@pytest.mark.parametrize("where", ["team/t-new.yaml", "t-new.yaml"])
def test_a_file_added_after_init_fails_the_pipeline_step(tmp_path, da_tools_env, where):
    out = tmp_path / "repo"
    _init(out)
    config_dir, base = _gitlab_step(out)
    ok = _run_step(out, config_dir, base)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    p = out / "conf.d" / where
    p.write_text("tenants:\n  t-new: {}\n", encoding="utf-8")
    red = _run_step(out, config_dir, base)
    assert red.returncode == 1, red.stdout + red.stderr
    assert where in red.stdout, red.stdout


def test_both_pipelines_carry_the_step_only_for_kustomize(tmp_path):
    kust, helm = tmp_path / "k", tmp_path / "h"
    _init(kust, nested=False)
    _init(helm, deploy="helm", nested=False)
    for f in (_GH, _GL):
        assert "--kustomize-base" in (kust / f).read_text(encoding="utf-8"), f
        assert "--kustomize-base" not in (helm / f).read_text(encoding="utf-8"), f
    gh = (kust / _GH).read_text(encoding="utf-8")
    assert "kustomize/base:/data/kustomize-base:ro" in gh
    assert "too old for this check" in gh  # an image without the flag: red, not skipped


_SSA = {"argocd.argoproj.io/sync-options": "ServerSideApply=true"}


def _base(tmp_path: Path, files: list[str], literals: list[str] | None = None,
          file_notes: dict | None = _SSA, gen_notes: dict | None = None) -> Path:
    base = tmp_path / "base"
    base.mkdir()
    gen = {"name": "threshold-config", "behavior": "create", "files": files}
    if literals is not None:
        gen["literals"] = literals
    if gen_notes is not None:
        gen["options"] = {"annotations": gen_notes}
    doc: dict = {"configMapGenerator": [gen]}
    if file_notes is not None:
        doc["generatorOptions"] = {"annotations": file_notes}
    (base / "kustomization.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    return base


def _conf(tmp_path: Path, rels: list[str]) -> Path:
    conf = tmp_path / "conf.d"
    for rel in ["_defaults.yaml", *rels]:
        p = conf / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("defaults: {}\n" if rel.endswith("_defaults.yaml")
                     else f"tenants:\n  {Path(rel).stem}: {{}}\n", encoding="utf-8")
    return conf


@pytest.mark.parametrize("rels, files, literals, rc, says", [
    # flat, listed exactly, no marker: the control
    (["t-a.yaml"], ["_defaults.yaml", "t-a.yaml"], None, 0, "lists all 2"),
    # nested, listed under its key (or as key=path), with the marker
    (["t/t-a.yaml"], ["_defaults.yaml", "t..t-a.yaml"], [".da-confd-encoding=path-v1"], 0, "lists all 2"),
    (["t/t-a.yaml"], ["_defaults.yaml", "t..t-a.yaml=../../conf.d/t/t-a.yaml"],
     [".da-confd-encoding=path-v1"], 0, "lists all 2"),
    # a key with no file
    (["t-a.yaml"], ["_defaults.yaml", "t-a.yaml", "gone.yaml"], None, 1, "gone.yaml"),
    # the marker missing for an encoded key, or there with none
    (["t/t-a.yaml"], ["_defaults.yaml", "t..t-a.yaml"], None, 1, ".da-confd-encoding"),
    (["t-a.yaml"], ["_defaults.yaml", "t-a.yaml"], [".da-confd-encoding=path-v1"], 1, ".da-confd-encoding"),
    # a nested file listed under its bare name is a missing file AND a stray key
    (["t/t-a.yaml"], ["_defaults.yaml", "t-a.yaml"], [".da-confd-encoding=path-v1"], 1, "t/t-a.yaml"),
])
def test_the_check(tmp_path, da_tools_env, rels, files, literals, rc, says):
    conf = _conf(tmp_path, rels)
    base = _base(tmp_path, files, literals)
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == rc, r.stdout + r.stderr
    assert says in r.stdout, r.stdout


def test_a_base_without_the_generator_fails(tmp_path, da_tools_env):
    conf = _conf(tmp_path, ["t-a.yaml"])
    base = tmp_path / "base"
    base.mkdir()
    (base / "kustomization.yaml").write_text("resources: []\n", encoding="utf-8")
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == 1 and "no configMapGenerator named threshold-config" in r.stdout, r.stdout


def _raw_base(tmp_path: Path, text: str) -> Path:
    base = tmp_path / "base"
    base.mkdir()
    (base / "kustomization.yaml").write_text(text, encoding="utf-8")
    return base


def test_a_kustomization_that_does_not_parse_fails_naming_it(tmp_path, da_tools_env):
    """A kustomization.yaml that does not parse as YAML is a base that cannot
    ship: the check fails (rc 1) naming the file — not a caller error, not a
    pass, and not read as "no generator"."""
    conf = _conf(tmp_path, ["t-a.yaml"])
    base = _raw_base(tmp_path, "configMapGenerator: [\n")
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "kustomization.yaml" in r.stdout, r.stdout
    assert "no configMapGenerator" not in r.stdout, r.stdout


@pytest.mark.parametrize("gen", [
    "  files: _defaults.yaml\n",            # a string, not a list
    "  files:\n  - 1\n",                    # a list, not of strings
    "  files: []\n  literals: {a: b}\n",    # literals not a list
])
def test_a_generator_whose_lists_are_not_strings_fails(tmp_path, da_tools_env, gen):
    """The check compares key names; a `files:` / `literals:` that is not a
    list of strings has none to compare, and is refused by name rather than
    read as an empty list (which would report every conf.d file missing)."""
    conf = _conf(tmp_path, ["t-a.yaml"])
    base = _raw_base(tmp_path, "configMapGenerator:\n- name: threshold-config\n" + gen)
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "are not lists of strings" in r.stdout, r.stdout


def test_a_nested_path_that_cannot_be_a_key_fails_naming_it(tmp_path, da_tools_env):
    """A subdirectory file whose path the encoding cannot carry (a `+` in the
    directory name) has no ConfigMap key, so no `files:` entry could list it:
    the check fails naming the path, instead of comparing keys it cannot
    form."""
    conf = _conf(tmp_path, ["t+x/t-a.yaml"])
    base = _base(tmp_path, ["_defaults.yaml"], [".da-confd-encoding=path-v1"])
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "cannot be ConfigMap keys" in r.stdout, r.stdout
    # The text output names the offending segment (the path itself is
    # printed in da-guard's redacted form).
    assert 'segment "t+x"' in r.stdout, r.stdout


def test_no_da_crdecode_is_a_caller_error_not_a_verdict(tmp_path, da_guard_env, monkeypatch):
    """Without a da-crdecode to read kustomization.yaml the way kustomize
    does, nothing is known about the base: rc 2 naming the file, never a
    pass or a fail."""
    monkeypatch.setenv("DA_CRDECODE_BINARY", str(tmp_path / "no-such-da-crdecode"))
    conf = _conf(tmp_path, ["t-a.yaml"])
    base = _base(tmp_path, ["_defaults.yaml", "t-a.yaml"])
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == 2, r.stdout + r.stderr
    assert "kustomization.yaml the way kustomize does" in r.stderr, r.stderr
    assert r.stdout == "", r.stdout


def test_text_output_names_a_missing_file_once(tmp_path, da_tools_env):
    """#4477: `missing` / `extra` are joined into the message itself, so the
    text output does not itemise them again under it."""
    conf = _conf(tmp_path, ["t-a.yaml", "t-b.yaml"])
    base = _base(tmp_path, ["_defaults.yaml", "t-a.yaml", "gone.yaml"])
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == 1, r.stdout + r.stderr
    assert r.stdout.count("t-b.yaml") == 1 and r.stdout.count("gone.yaml") == 1, r.stdout


# ── #4477: the ConfigMap is applied server-side only, and must fit 1 MiB ──

@pytest.mark.parametrize("file_notes, gen_notes, rc", [
    (_SSA, None, 0),                                   # generatorOptions (what init writes)
    (None, _SSA, 0),                                   # the generator's own options
    ({"x": "y"}, _SSA, 0),                             # merged, as kustomize merges them
    (None, None, 1),                                   # neither
    ({"argocd.argoproj.io/sync-options": "Prune=false"}, None, 1),  # another value
    # Argo CD reads a comma-separated list of options
    ({"argocd.argoproj.io/sync-options": "Prune=false, ServerSideApply=true"}, None, 0),
    ({"argocd.argoproj.io/sync-options": "ServerSideApply=truex"}, None, 1),
    # the generator's own options win over generatorOptions on the same key
    (_SSA, {"argocd.argoproj.io/sync-options": "Prune=false"}, 1),
])
def test_the_base_must_ask_argo_for_server_side_apply(tmp_path, da_tools_env,
                                                     file_notes, gen_notes, rc):
    conf = _conf(tmp_path, ["t-a.yaml"])
    base = _base(tmp_path, ["_defaults.yaml", "t-a.yaml"],
                 file_notes=file_notes, gen_notes=gen_notes)
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == rc, r.stdout + r.stderr
    if rc:
        # the remedy is the build-and-pipe the pipelines run: `kubectl apply
        # -k` cannot take --load-restrictor, which the linked layout needs
        assert "ServerSideApply=true" in r.stdout, r.stdout
        assert "--load-restrictor LoadRestrictionsNone" in r.stdout, r.stdout
        assert "kubectl apply --server-side --force-conflicts -f -" in r.stdout, r.stdout
        assert "apply -k" not in r.stdout and "--server-side -k" not in r.stdout, r.stdout


def test_common_annotations_reach_the_configmap_too(tmp_path, da_tools_env):
    conf = _conf(tmp_path, ["t-a.yaml"])
    base = _base(tmp_path, ["_defaults.yaml", "t-a.yaml"], file_notes=None)
    k = base / "kustomization.yaml"
    doc = yaml.safe_load(k.read_text(encoding="utf-8"))
    doc["commonAnnotations"] = dict(_SSA)
    k.write_text(yaml.safe_dump(doc), encoding="utf-8")
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == 0, r.stdout + r.stderr


def test_init_writes_a_base_that_asks_for_server_side_apply(tmp_path, da_tools_env):
    """The base `da-tools init` writes passes the annotation check as written."""
    out = tmp_path / "repo"
    _init(out, nested=False)
    config_dir, base = _gitlab_step(out)
    text = (out / base / "kustomization.yaml").read_text(encoding="utf-8")
    assert "ServerSideApply=true" in text, text
    ok = _run_step(out, config_dir, base)
    assert ok.returncode == 0, ok.stdout + ok.stderr


def test_a_tree_over_one_mib_fails_naming_the_largest_files(tmp_path, da_tools_env):
    """Over the 1 MiB `data` limit the apply refuses the whole object and
    names no file; the check fails first and names the largest keys."""
    conf = _conf(tmp_path, ["t-a.yaml", "t-big.yaml"])
    pad = "# " + "x" * 98 + "\n"
    (conf / "t-big.yaml").write_text("tenants:\n  t-big: {}\n" + pad * 10_600, encoding="utf-8")
    base = _base(tmp_path, ["_defaults.yaml", "t-a.yaml", "t-big.yaml"])
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "1048576" in r.stdout and "t-big.yaml" in r.stdout, r.stdout


def test_a_tree_just_under_one_mib_passes(tmp_path, da_tools_env):
    conf = _conf(tmp_path, ["t-a.yaml", "t-big.yaml"])
    head = "tenants:\n  t-big: {}\n"
    others = sum((conf / n).stat().st_size for n in ("_defaults.yaml", "t-a.yaml"))
    (conf / "t-big.yaml").write_text(
        head + "#" * (1_048_576 - others - len(head) - 1) + "\n", encoding="utf-8")
    base = _base(tmp_path, ["_defaults.yaml", "t-a.yaml", "t-big.yaml"])
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == 0, r.stdout + r.stderr


def test_a_copy_in_the_base_is_measured_not_its_conf_d_original(tmp_path, da_tools_env):
    """A base that copies (not links) a conf.d file ships the copy: a stale
    copy over 1 MiB fails though conf.d itself is small."""
    conf = _conf(tmp_path, ["t-a.yaml"])
    base = _base(tmp_path, ["_defaults.yaml", "t-a.yaml"])
    (base / "_defaults.yaml").write_text("defaults: {}\n", encoding="utf-8")
    (base / "t-a.yaml").write_text("tenants:\n  t-a: {}\n" + "#" * 1_100_000 + "\n",
                                   encoding="utf-8")
    r = _run_step(tmp_path, str(conf), str(base))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "1048576" in r.stdout and "t-a.yaml" in r.stdout, r.stdout
