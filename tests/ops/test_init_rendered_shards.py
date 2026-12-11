"""`--deploy kustomize` ships the committed split of conf.d (ADR-042, #4477).

The kustomize tree no longer builds a ConfigMap from conf.d itself: the PR
author commits `kustomize/base/rendered/` — conf.d split into immutable
`threshold-config-<hash>` shards by `da-tools guard confd-split` — and the
base lists that file. Three things keep the committed copy equal to conf.d,
each held here by running it, not by matching its text:

1. The CI validate job splits conf.d again and fails on any difference. The
   GitLab step is read out of the generated pipeline and run as GitLab would,
   with `da-tools` resolving to this checkout's dispatcher and da-guard; the
   GitHub step runs the split in docker, so it is held to carry the same
   comparison as the GitLab one.
2. init writes `rendered/` itself, so the tree it leaves passes that check.
3. The pre-commit hook `da-render-shards` re-renders on every commit — a
   commit that only deletes a conf.d file included, run through real
   pre-commit — with the same arguments the README gives.

Not held here: that a built overlay ships the shards (see
``tests/ops/test_generated_kustomize_build.py``).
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
_DIFF = f'diff -ru "{_RENDERED}" "$out"'


def _init(out: Path, *extra: str) -> None:
    proc = subprocess.run(
        [sys.executable, str(INIT), "--ci", "both", "--deploy", "kustomize",
         "--tenants", "t-one", "--rule-packs", "mariadb", "--non-interactive",
         "-o", str(out), *extra],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr[-800:]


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
    item = _validate_split_item(doc)
    return _run_item(repo, f'MONITORING_NS={shlex.quote(doc["variables"]["MONITORING_NS"])}\n'
                     + item, bin_dir, doc["variables"]["CONFIG_DIR"])


def _split(repo: Path, out: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(DISPATCH), "confd-split", "--config-dir",
         str(repo / "conf.d"), "--out-dir", str(out), "--namespace", "monitoring"],
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S)
    assert proc.returncode == 0, proc.stderr


def _files(d: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(d.iterdir())}


# ── 2. init writes the split ───────────────────────────────────────────────
def test_init_writes_the_split_of_the_conf_d_it_wrote(kust_repo, tmp_path):
    fresh = tmp_path / "fresh"
    _split(kust_repo, fresh)
    assert _files(kust_repo / _RENDERED) == _files(fresh)
    assert set(_files(fresh)) == {"configmaps.yaml", "values.yaml"}


def test_the_rendered_files_are_in_the_init_ledger(kust_repo):
    """A re-run of init must know it wrote them, as every other file it writes."""
    ledger = yaml.safe_load((kust_repo / ".da-init.yaml").read_text(encoding="utf-8"))
    text = yaml.safe_dump(ledger)
    for name in ("configmaps.yaml", "values.yaml"):
        assert f"{_RENDERED}/{name}" in text, text


def test_the_base_lists_the_rendered_shards_and_nothing_else(kust_repo):
    base = yaml.safe_load((kust_repo / "kustomize/base/kustomization.yaml")
                          .read_text(encoding="utf-8"))
    assert base["resources"] == ["rendered/configmaps.yaml"], base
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
    gh = yaml.safe_load((kust_repo / _GH).read_text(encoding="utf-8"))
    steps = [s.get("run", "") for s in gh["jobs"]["validate"]["steps"]]
    split = [s for s in steps if "guard confd-split" in s]
    assert len(split) == 1, split
    assert _DIFF in split[0], split[0]
    # The split must name the same namespace as the one committed, or every
    # shard differs in metadata.namespace and every PR is red.
    assert '--namespace "${{ env.MONITORING_NS }}"' in split[0], split[0]
    assert gh["env"]["MONITORING_NS"] == "monitoring", gh["env"]
    assert _DIFF in _validate_split_item(_gitlab(kust_repo))


def test_an_offset_tree_compares_its_own_rendered_dir(tmp_path, da_guard_env):
    """`-o alerting/` inside a git repo: the check runs from the repo root."""
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True, timeout=TIMEOUT_S)
    _init(root / "alerting")
    item = _validate_split_item(_gitlab(root / "alerting"))
    assert f'diff -ru "alerting/{_RENDERED}" "$out"' in item, item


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
