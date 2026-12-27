"""The manual steps in tests/e2e-bench/README.md work from a clean checkout.

`make bench-e2e` runs scripts/ops/bench_e2e_run.sh; the page repeats its steps
for someone who wants to stop in between. Two of them went missing there:

  * the fixture generator exits 2 without a da-guard binary;
  * a bench-results/ that Docker creates belongs to root, and aggregate.py,
    run by the user, cannot write its report into it.
"""
from __future__ import annotations

import re
from pathlib import Path

_README = Path(__file__).resolve().parents[2] / "tests/e2e-bench/README.md"


def _manual_steps() -> str:
    text = _README.read_text(encoding="utf-8")
    section = text.split("## 手動執行每一步", 1)[1]
    match = re.search(r"```bash\n(.*?)```", section, re.S)
    assert match, "the manual steps' code block is gone"
    return match.group(1)


def _before(steps: str, first: str, then: str) -> bool:
    assert then in steps, f"{then!r} is no longer a step"
    return first in steps.split(then, 1)[0]


def test_da_guard_is_built_before_the_fixture() -> None:
    steps = _manual_steps()
    assert _before(steps, "da-guard-build", "generate_tenant_fixture.py")
    assert _before(steps, "export DA_GUARD_BINARY=", "generate_tenant_fixture.py")


def test_the_results_directory_exists_before_docker_mounts_it() -> None:
    assert _before(_manual_steps(), "mkdir -p bench-results", "docker compose up")
