"""check_promtool_matches_image.sh — the bump-PR-only byte comparison (#4958).

The comparison itself needs docker; a stub on PATH stands in for it, serving
a chosen file as the image's /bin/promtool. The deployed ref is still read for
real (ci_image_mirror.py prom-image, through da-crdecode).
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO / "scripts" / "ops" / "check_promtool_matches_image.sh"
_BASH = shutil.which("bash") or "bash"

_STUB_DOCKER = """#!/usr/bin/env bash
case "$1" in
  create) echo stub-cid ;;
  cp) cp "$STUB_IMAGE_PROMTOOL" "$3" ;;
  rm) : ;;
  *) echo "stub docker: unexpected $*" >&2; exit 9 ;;
esac
"""


def _run(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([_BASH, str(_SCRIPT), *args], cwd=_REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=120, env=env)


def _head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=_REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=30, check=True).stdout.strip()


def test_wrong_arguments_cannot_run():
    assert _run("/nonexistent").returncode == 2


def test_not_a_pull_request_skips_green(tmp_path):
    got = _run(str(tmp_path / "promtool"), "")
    assert got.returncode == 0, got.stderr
    assert "not a pull request" in got.stdout


def test_a_pr_that_moves_no_pin_skips_green(tmp_path):
    """BASE = HEAD: nothing watched differs, so nothing is pulled."""
    got = _run(str(tmp_path / "promtool"), _head())
    assert got.returncode == 0, got.stderr
    assert "skipped" in got.stdout


_MANIFEST = "k8s/03-monitoring/deployment-prometheus.yaml"


def _git(*args: str, env: dict | None = None, data: str | None = None) -> str:
    return subprocess.run(["git", *args], cwd=_REPO, capture_output=True, text=True,
                          encoding="utf-8", timeout=60, check=True, env=env,
                          input=data).stdout.strip()


def _ident_env(tmp_path: Path) -> dict:
    """A scratch index, and a git identity: CI runners have none, and
    commit-tree refuses without one (rc 128)."""
    who = {f"GIT_{r}_{k}": v for r in ("AUTHOR", "COMMITTER")
           for k, v in (("NAME", "synthetic"), ("EMAIL", "synthetic@invalid"))}
    return dict(os.environ, GIT_INDEX_FILE=str(tmp_path / "index"), **who)


def _base_with_manifest(tmp_path: Path, old: str, new: str) -> str:
    """A commit that is HEAD with one edit to the manifest, built through a
    scratch index: the shallow checkout has no older manifest to diff against,
    and neither the work tree nor the real index is touched."""
    env = _ident_env(tmp_path)
    text = _git("show", f"HEAD:{_MANIFEST}") + "\n"
    assert old in text, old
    blob = _git("hash-object", "-w", "--stdin", data=text.replace(old, new, 1))
    _git("read-tree", "HEAD", env=env)
    _git("update-index", "--cacheinfo", f"100644,{blob},{_MANIFEST}", env=env)
    tree = _git("write-tree", env=env)
    return _git("commit-tree", tree, "-p", "HEAD", "-m", "synthetic base", env=env)


def _base_without_manifest(tmp_path: Path) -> str:
    """HEAD with the manifest removed: a base it cannot be read from."""
    env = _ident_env(tmp_path)
    _git("read-tree", "HEAD", env=env)
    _git("update-index", "--force-remove", _MANIFEST, env=env)
    tree = _git("write-tree", env=env)
    return _git("commit-tree", tree, "-p", "HEAD", "-m", "synthetic base", env=env)


def _head_prom_ref() -> str:
    import re
    m = re.search(r"image:\s*(prom/prometheus:\S+)", _git("show", f"HEAD:{_MANIFEST}"))
    assert m, "no prom/prometheus image in the manifest"
    return m.group(1)


def test_a_pr_that_edits_the_manifest_but_not_the_image_skips(tmp_path):
    """Resources, args, comments … are not a bump: nothing is pulled."""
    base = _base_with_manifest(tmp_path, "\n", "\n# a line the PR removed\n")
    got = _run(str(tmp_path / "promtool"), base)
    assert got.returncode == 0, got.stderr
    assert "skipped" in got.stdout, got.stdout


@pytest.fixture
def stub_env(tmp_path, da_crdecode_binary):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(_STUB_DOCKER, encoding="utf-8")
    docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
    image_promtool = tmp_path / "image-promtool"
    image_promtool.write_bytes(b"\x7fELF the image's promtool")
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
               DA_CRDECODE_BINARY=da_crdecode_binary, STUB_IMAGE_PROMTOOL=str(image_promtool))
    env.pop("CI_IMAGE_MIRROR", None)
    return env, image_promtool


def test_identical_binaries_pass(stub_env, tmp_path):
    env, image_promtool = stub_env
    mine = tmp_path / "promtool"
    mine.write_bytes(image_promtool.read_bytes())
    got = _run(str(mine), "always", env=env)
    assert got.returncode == 0, got.stderr
    assert "prom/prometheus:" in got.stdout and "identical" in got.stdout


def test_different_binaries_fail(stub_env, tmp_path):
    env, _ = stub_env
    mine = tmp_path / "promtool"
    mine.write_bytes(b"\x7fELF a tarball promtool of another release")
    got = _run(str(mine), "always", env=env)
    assert got.returncode == 1, (got.stdout, got.stderr)
    assert "is not the deployed image's /bin/promtool" in got.stderr


def test_a_pr_that_moves_the_deployed_image_compares(stub_env, tmp_path):
    env, image_promtool = stub_env
    base = _base_with_manifest(tmp_path, "prom/prometheus:v", "prom/prometheus:v0.")
    mine = tmp_path / "promtool"
    mine.write_bytes(image_promtool.read_bytes())
    got = _run(str(mine), base, env=env)
    assert got.returncode == 0, got.stderr
    assert "comparing" in got.stdout and "identical" in got.stdout, got.stdout


def test_a_comment_naming_the_head_ref_does_not_hide_a_moved_image(stub_env, tmp_path):
    """Only the `image:` field is the ref: a comment naming HEAD's ref above a
    base image that differs must not read as "nothing moved"."""
    env, image_promtool = stub_env
    base = _base_with_manifest(
        tmp_path, "image: prom/prometheus:v",
        f"# was {_head_prom_ref()}\n        image: prom/prometheus:v0.")
    mine = tmp_path / "promtool"
    mine.write_bytes(image_promtool.read_bytes())
    got = _run(str(mine), base, env=env)
    assert got.returncode == 0, got.stderr
    assert "comparing" in got.stdout, got.stdout


def test_a_base_without_the_manifest_compares(stub_env, tmp_path):
    env, image_promtool = stub_env
    base = _base_without_manifest(tmp_path)
    mine = tmp_path / "promtool"
    mine.write_bytes(image_promtool.read_bytes())
    got = _run(str(mine), base, env=env)
    assert got.returncode == 0, (got.stdout, got.stderr)
    assert "comparing" in got.stdout and "identical" in got.stdout, got.stdout


def test_a_scratch_dir_it_cannot_make_is_rc2_not_a_mismatch(stub_env, tmp_path):
    env, image_promtool = stub_env
    mine = tmp_path / "promtool"
    mine.write_bytes(image_promtool.read_bytes())
    got = _run(str(mine), "always", env=dict(env, TMPDIR=str(tmp_path / "absent")))
    assert got.returncode == 2, (got.stdout, got.stderr)
    assert "mktemp" in got.stderr, got.stderr


def test_ci_runs_it_after_installing_promtool_on_the_pr_base():
    """Wired into Lint Rule Packs right after Install promtool, with the PR's
    base commit (empty on a push: the script then skips)."""
    import yaml
    job = yaml.safe_load((_REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]["lint-rule-packs"]
    names = [s.get("name") for s in job["steps"]]
    i = names.index("promtool is the deployed image's (bump PRs only)")
    assert names[i - 1] == "Install promtool", names[i - 1]
    step = job["steps"][i]
    assert step["env"]["BASE_SHA"] == "${{ github.event.pull_request.base.sha }}"
    assert "check_promtool_matches_image.sh /usr/local/bin/promtool \"$BASE_SHA\"" in step["run"]
