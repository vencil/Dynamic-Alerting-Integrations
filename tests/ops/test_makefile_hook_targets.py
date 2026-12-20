"""A make target named after a pre-commit hook runs that hook; it does not
restate the hook's command (#5021 PR-4).

Nine `*-check` targets used to carry their own copy of the hook's `entry`
(script path, flags, `--config-dir`, the da-guard prerequisites). The two
copies drifted the way copies do: the hooks went through
`with_da_binaries.sh`, the make side through its own prerequisites, and a
flag added to one was not in the other. The hook is now the one copy and the
target is `pre-commit run <id> --all-files` (plus `--hook-stage manual` for a
manual-only hook, without which pre-commit runs nothing).

Read from make's rule database, not the Makefile text, so a target generated
by `$(eval)` or moved into an included `.mk` is still seen.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
AUTO = {"pre-commit", "commit"}

needs_make = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("make") is None,
    reason="needs GNU make to answer for its own rule database")


def recipes(db: str) -> dict[str, list[str]]:
    """{target: recipe lines} from `make --print-data-base`. PURE."""
    out: dict[str, list[str]] = {}
    files = db.split("\n# Files\n", 1)
    if len(files) != 2:
        raise AssertionError("make's database has no '# Files' section; nothing was read")
    for para in files[1].split("\n\n"):
        lines = para.splitlines()
        rule = next((ln for ln in lines if re.match(r"^[^\s#][^:=]*:(?!=)", ln)), None)
        if rule is None:
            continue
        body = [ln[1:] for ln in lines if ln.startswith("\t")]
        for name in rule.split(":", 1)[0].split():
            out[name] = body
    return out


def violations(targets: dict[str, list[str]], hooks: dict[str, dict]) -> list[str]:
    """A message per make target sharing a hook's id that does not just run it. PURE."""
    out = []
    for name in sorted(set(targets) & set(hooks)):
        stages = hooks[name].get("stages")
        manual = stages is not None and "manual" in stages and not AUTO & set(stages)
        want = ["pre-commit", "run", name, *(["--hook-stage", "manual"] if manual else []),
                "--all-files"]
        got = [ln.lstrip("@").split() for ln in targets[name] if ln.strip()]
        if got != [want]:
            out.append(f"{name}: recipe {targets[name]!r} — want exactly `{' '.join(want)}` "
                       f"(the hook in .pre-commit-config.yaml is the one copy of the command)")
    return out


def _hooks() -> dict[str, dict]:
    cfg = yaml.safe_load((REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    return {h["id"]: h for r in cfg["repos"] for h in r.get("hooks") or []}


@needs_make
def test_make_targets_named_after_a_hook_run_the_hook() -> None:
    proc = subprocess.run(["make", "--print-data-base", "--question"], cwd=REPO,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=False, timeout=120)
    assert proc.returncode in (0, 1), proc.stderr
    targets, hooks = recipes(proc.stdout), _hooks()
    shared = set(targets) & set(hooks)
    # Anti-vacuity: the nine targets this was written for.
    assert {"adr-index-check", "error-contract-check", "verify-diff-check"} <= shared, shared
    problems = violations(targets, hooks)
    assert not problems, "\n".join(problems)


def test_the_rule_can_fail() -> None:
    hooks = {"x-check": {"id": "x-check"}, "m-check": {"id": "m-check", "stages": ["manual"]},
             "b-check": {"id": "b-check", "stages": ["pre-commit", "manual"]}}
    good = {"x-check": ["@pre-commit run x-check --all-files"],
            "m-check": ["@pre-commit run m-check --hook-stage manual --all-files"],
            "b-check": ["pre-commit run b-check --all-files"],
            "unrelated": ["python3 x.py --check"]}
    assert violations(good, hooks) == []
    bad = {"x-check": ["@python3 scripts/x.py --check"],
           "m-check": ["@pre-commit run m-check --all-files"],
           "b-check": ["@pre-commit run b-check --all-files", "@echo extra"]}
    assert [v.split(":")[0] for v in violations(bad, hooks)] == ["b-check", "m-check", "x-check"]
