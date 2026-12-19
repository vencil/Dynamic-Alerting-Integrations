"""`scripts/ops/ci_flake_retry.py` parses its flags (#3605).

It took the first token it did not know as the command to run: `--help` (or
any `--xxx`) crashed with FileNotFoundError (rc 2 by the crash rule, no
usage). Now `--help` is rc 0 with the usage, an unknown flag is argparse's
named refusal (rc 2), and a command that is not there is a named rc 2.

ci_flake_retry keeps `--` optional (owner, option A): options end at the first
operand, as GNU `timeout` / `env` do.

The three Go codemods this file also covered (`add_t_parallel`,
`route_metrics_through_field`, `use_get_metrics`) were one-off migrations with
no caller left and were removed in #5021.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
OPS = REPO_ROOT / "scripts" / "ops"
_ENV = {k: v for k, v in os.environ.items()
        if k not in ("PYTHONUNBUFFERED", "DA_TEST_CRASH_EXIT_CODE")}
CRASH = "unexpected internal error"


def _run(tool: str, *argv: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(OPS / tool), *argv], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120,
                          env=_ENV, cwd=cwd)


@pytest.mark.parametrize("flag", ["--help", "-h"])
def test_help_prints_the_usage_and_is_rc_0(flag):
    proc = _run("ci_flake_retry.py", flag)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("usage:"), proc.stdout
    assert CRASH not in proc.stderr


# ── ci_flake_retry ───────────────────────────────────────────────────────

@pytest.mark.parametrize("argv", [["--bogus", "--", sys.executable, "-c", "print('RAN')"],
                                  ["--bogus", sys.executable, "-c", "print('RAN')"]])
def test_ci_flake_retry_refuses_an_unknown_option_and_runs_nothing(argv):
    """Without `--` the unknown option used to be run as the command."""
    proc = _run("ci_flake_retry.py", *argv)
    assert proc.returncode == 2, proc.stderr
    assert "unrecognized arguments: --bogus" in proc.stderr
    assert "RAN" not in proc.stdout


@pytest.mark.parametrize("argv", [["no-such-command-3605", "x"], ["--", "no-such-command-3605"]])
def test_ci_flake_retry_names_a_command_it_cannot_run(argv):
    proc = _run("ci_flake_retry.py", *argv)
    assert proc.returncode == 2, proc.stderr
    assert "cannot run 'no-such-command-3605'" in proc.stderr
    assert CRASH not in proc.stderr


@pytest.mark.parametrize("sep", [[], ["--"]])
def test_ci_flake_retry_still_runs_a_command_with_or_without_the_separator(sep):
    proc = _run("ci_flake_retry.py", *sep, sys.executable, "-c", "print('RAN')")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "RAN\n"
