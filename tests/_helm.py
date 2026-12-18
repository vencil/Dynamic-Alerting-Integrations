"""Rendering a chart in a test: the one place `helm template` is spelled (#4966).

  * `argv(chart, *args, release="t")` — the command line, for a caller that
    adds to it or hands it to its own runner.
  * `render(chart, *args, release="t", timeout=120, check=False, cwd=None)` —
    runs it and returns the `CompletedProcess` (UTF-8 text, stdout and stderr
    captured, undecodable bytes replaced so a binary blob in an error message
    cannot turn a render failure into a `UnicodeDecodeError`).

Whether a missing `helm` skips or FAILS is decided in one place,
`tests/_helm_gate.py` (`skip_or_fail_without_helm`); `render` asks it before
it runs, so a render reached without a `needs_helm` mark still cannot skip
where helm is required. Arguments are passed through untouched: a test's own
`-f` / `--set` go after `baseline_args(chart)` from tests/helm/_render_baseline.py
exactly as before. tests/lint/test_test_source_shapes.py keeps a bare
`["helm", "template", ...]` list out of the rest of tests/.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from _helm_gate import skip_or_fail_without_helm


def argv(chart: str | Path, *args: str, release: str = "t") -> list[str]:
    """`["helm", "template", release, str(chart), *args]`."""
    return ["helm", "template", release, str(chart), *args]


def render(chart: str | Path, *args: str, release: str = "t", timeout: float = 120,
           check: bool = False, cwd: str | Path | None = None,
           ) -> subprocess.CompletedProcess:
    """`helm template` of *chart*; skip or fail first when helm is absent."""
    skip_or_fail_without_helm()
    return subprocess.run(
        argv(chart, *args, release=release), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, check=check, cwd=cwd)
