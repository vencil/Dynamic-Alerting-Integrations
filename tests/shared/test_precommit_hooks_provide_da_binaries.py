"""Every local pre-commit hook that runs a scripts/tools Python program gets all three Go readers (#4422).

Which readers a tool reaches is decided by the library under it, not by the
hook's author: `threshold-reachability-check` read rule files through da-read
(`_lib_consumer_read.prometheus_rule_files`) while its entry provided only
da-guard and da-crdecode, and it passed only where the environment happened to
have da-read. So the entry does not choose: every such hook starts with
`scripts/ops/with_da_binaries.sh`, which provides all three, and this test pins
that by the hooks' own entries — a new hook that forgets it fails here, whatever
it reads today.

Only Python programs are selected: the readers are reached through
`_lib_consumer_read`, a Python library. A hook that runs a shell script under
scripts/tools (the secret scan, the Playwright spec lint) reaches none of them,
and `test_e2e_spec_lint` requires that hook's entry to be the script alone.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

from _workflow_steps import load_precommit

REPO = Path(__file__).resolve().parents[2]
WRAPPER = REPO / "scripts" / "ops" / "with_da_binaries.sh"
PREFIX = "bash scripts/ops/with_da_binaries.sh "
READERS = {"da-read": "DA_READ_BINARY", "da-guard": "DA_GUARD_BINARY",
           "da-crdecode": "DA_CRDECODE_BINARY"}
_BASH = shutil.which("bash") or "bash"


def _local_hooks() -> list[dict]:
    config = load_precommit(REPO / ".pre-commit-config.yaml")
    return [h for r in config["repos"] if r["repo"] == "local" for h in r["hooks"]]


_TOOL_PROGRAM = re.compile(r"scripts/tools/\S+\.py\b")


def _runs_tools(hook: dict) -> bool:
    return bool(_TOOL_PROGRAM.search(" ".join([hook.get("entry", ""), *hook.get("args", [])])))


def test_every_hook_that_runs_a_scripts_tools_program_starts_with_the_wrapper():
    hooks = [h for h in _local_hooks() if _runs_tools(h)]
    # Non-vacuous: the selection reaches the bulk of the local hooks.
    assert len(hooks) >= 100, len(hooks)
    bad = [f"{h['id']}: {h['entry'][:80]}" for h in hooks if not h["entry"].startswith(PREFIX)]
    assert not bad, (f"hooks that run a scripts/tools Python program must start with `{PREFIX.strip()}` "
                     "(it provides da-read, da-guard and da-crdecode):\n  " + "\n  ".join(bad))


def test_the_wrapper_is_not_stacked():
    # One prefix: a second copy would only cost another make start-up.
    stacked = [h["id"] for h in _local_hooks() if h.get("entry", "").count("with_da_binaries.sh") > 1]
    assert not stacked, stacked


def _fake_make(tmp_path: Path) -> tuple[Path, Path]:
    """A `make` that records its arguments and builds nothing."""
    log = tmp_path / "make.log"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    make = bindir / "make"
    make.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n', encoding="utf-8")
    make.chmod(make.stat().st_mode | stat.S_IXUSR)
    return bindir, log


def _run(tmp_path: Path, env_extra: dict[str, str]) -> tuple[dict[str, str], str]:
    bindir, log = _fake_make(tmp_path)
    env = {k: v for k, v in os.environ.items() if k not in READERS.values()}
    env["PATH"] = f"{bindir}{os.pathsep}{env.get('PATH', '')}"
    env.update(env_extra)
    out = subprocess.run([_BASH, str(WRAPPER), "env"], env=env, capture_output=True,
                         text=True, encoding="utf-8", check=True, timeout=60).stdout
    got = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    return {v: got.get(v, "") for v in READERS.values()}, (log.read_text(encoding="utf-8") if log.exists() else "")


def test_readers_that_are_set_are_kept_and_nothing_is_built(tmp_path):
    given = {var: f"/given/{name}" for name, var in READERS.items()}
    got, made = _run(tmp_path, given)
    assert got == given
    assert made == "", made


def test_the_missing_readers_are_built_in_one_make_run_and_exported(tmp_path):
    got, made = _run(tmp_path, {"DA_GUARD_BINARY": "/given/da-guard", "DA_READ_BINARY": "  "})
    assert got == {"DA_READ_BINARY": str(REPO / ".build" / "da-read"),
                   "DA_GUARD_BINARY": "/given/da-guard",
                   "DA_CRDECODE_BINARY": str(REPO / ".build" / "da-crdecode")}
    runs = made.splitlines()
    assert len(runs) == 1, runs
    args = runs[0].split()
    assert "-j3" in args and set(a for a in args if a.endswith("-build")) == {
        "da-read-build", "da-crdecode-build"}, args
