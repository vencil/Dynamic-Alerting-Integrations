"""What a portal save needs from the try-local stack, checked without Docker.

The nightly smoke saves for real; these hold its two preconditions per PR.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
TRY_LOCAL = REPO_ROOT / "try-local"
SH = shutil.which("sh")


def test_the_generator_mounts_the_checkout_layout():
    """The tools find docs/schemas/ from the tree's root, which is the
    directory holding the scripts/tools they run from. Without the tenant
    schema there, every judgement fails and no save passes."""
    compose = yaml.safe_load((TRY_LOCAL / "docker-compose.yaml").read_text(encoding="utf-8"))
    mounts = dict(v.split(":")[:2] for v in compose["services"]["generator"]["volumes"])
    root = mounts["../scripts/tools"].removesuffix("/scripts/tools")
    assert mounts["../scripts/tools"] == f"{root}/scripts/tools"
    assert mounts.get("../docs/schemas") == f"{root}/docs/schemas"
    entry = [ln for ln in (TRY_LOCAL / "generator/Dockerfile").read_text(encoding="utf-8").splitlines()
             if ln.startswith("ENTRYPOINT")]
    assert entry == [f'ENTRYPOINT ["python3", "{root}/scripts/tools/ops/generator_service.py"]']


@pytest.mark.skipif(os.name == "nt" or SH is None or shutil.which("git") is None,
                    reason="needs sh, git and POSIX modes")
def test_the_seed_leaves_a_clean_repo_tenant_api_can_write(tmp_path):
    """tenant-api runs as another uid and refuses a tenant whose file differs
    from HEAD, so each start commits what changed on the host."""
    conf = tmp_path / "conf.d"
    conf.mkdir()
    (conf / "t.yaml").write_text("tenants: {}\n", encoding="utf-8")
    (conf / "t.yaml").chmod(0o644)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"HOME": str(tmp_path), "CONF_DIR": str(conf)}

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(conf), *args], env=env, check=True, timeout=30,
                              capture_output=True, text=True, encoding="utf-8").stdout

    def seed() -> None:
        subprocess.run([SH, str(TRY_LOCAL / "seed/git-init.sh")], env=env, check=True, timeout=30)

    seed()
    for path in (conf, conf / "t.yaml", conf / ".git"):
        assert path.stat().st_mode & 0o002, f"{path} is not writable by tenant-api"
    (conf / "t.yaml").write_text("tenants: {}\n# edited on the host\n", encoding="utf-8")
    seed()
    assert git("status", "--porcelain") == ""
    seed()
    assert git("rev-list", "--count", "HEAD").strip() == "2", "a start with no change adds no commit"

    # A save's commit creates its object folders as tenant-api's uid, after the
    # seed's chmod. They must let the host's user delete the clone.
    (conf / "t.yaml").write_text("tenants: {}\n# saved in the portal\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(conf), "commit", "-qam", "save"], env=env, check=True, timeout=30, umask=0o022)
    locked = [d for d in (conf / ".git").rglob("*") if d.is_dir() and not d.stat().st_mode & 0o002]
    assert not locked, f"only tenant-api can delete what is in {locked}"
