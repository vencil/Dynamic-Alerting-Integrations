"""test_rulepack_promtool_make.py — `make rulepack-promtool-test` fails when
any promtool test file fails, not only the last one.

The target runs against a stand-in `promtool` that fails on the FIRST test
file and passes every other: a recipe that loops over the files and keeps
the last rc exits 0 there.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("make") is None or shutil.which("bash") is None,
    reason="the target is a make recipe run by a POSIX shell")

_FAKE = """#!/usr/bin/env bash
# stand-in promtool: fail when the first rule test file is among the arguments
first="$(cd "$REPO" && ls tests/rulepacks/*_test.yaml | head -n1)"
for a in "$@"; do
  [ "$a" = "$first" ] && { echo "FAILED: $a" >&2; exit 1; }
done
exit 0
"""


def test_a_failing_first_file_fails_the_target(tmp_path):
    fake = tmp_path / "promtool"
    fake.write_text(_FAKE, encoding="utf-8")
    fake.chmod(0o755)
    env = dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}", REPO=str(REPO))
    proc = subprocess.run(
        ["make", "-s", "rulepack-promtool-test"], cwd=REPO, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert proc.returncode != 0, (proc.stdout, proc.stderr)
    assert "FAILED: tests/rulepacks/" in proc.stderr
