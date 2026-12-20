#!/usr/bin/env python3
"""Run, in CI's Lint job, every pre-commit hook that CI runs nowhere else (#5021 PR-4).

Which hooks that is follows from two files, not from a list in ci.yml:

  every auto- or manual-stage hook in .pre-commit-config.yaml
  minus every hook tests/lint/precommit-ci-ledger.yaml accounts for
  (another job runs the same check, a pytest reds on it, or it cannot mean
  anything in CI — the ledger says which, with evidence)
  minus every hook a ci.yml step already ENFORCES by id (`pre-commit run <id>`,
  such as ci-lock-check, which needs PyPI and so runs only when its inputs
  change: running it here too would undo that).

A by-id call enforces only when its failure fails the run: neither its step
nor its job carries `if:` (a skipped step enforces nothing) or a truthy
`continue-on-error:`, and no `||` follows the call on its logical line
(`|| true`, `|| :`, `|| echo …` swallow the rc; only `|| exit <n>` with
n != 0 and `|| false` keep it). A call that does not enforce leaves the hook
in Lint. ci-lock-check stays out: its step has no `if:` key — the
diff-scoping (#5011) is a shell `if` INSIDE `run:`, and both branches are a
bare call, so whichever runs, its rc is the step's.

Only ci.yml counts, the workflow that holds this Lint job: a by-id call in a
scheduled or otherwise narrower workflow must not take a hook out of every
PR's Lint run. A hook called there and nowhere in ci.yml simply runs twice.
The by-id calls are read the way tests/lint/test_precommit_ci_ledger.py reads
them; tests/ops/test_ci_lint_hooks.py pins the two readings to the same set.

The Lint job used to name each hook on its own line (87 of them). A hook added
to the config then had no CI entry point until someone also added the line,
and tests/lint/test_precommit_ci_ledger.py was the only thing noticing. Now a
new hook runs in CI by default; keeping it out takes a ledger entry with a
reason. That ledger test still holds every hook to exactly one of the two.

Each hook runs as its own `pre-commit run <id> --all-files` (a manual-only hook
with `--hook-stage manual`, without which pre-commit runs nothing), and a
failure does not stop the rest: the run reports every red hook, then exits 1. Exit 2 when the inputs cannot be read — never "no hooks, green".

  ci_lint_hooks.py           run them
  ci_lint_hooks.py --list    print `<id>` or `<id> --hook-stage manual`, one per line
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

# _lib_exitcodes / _lib_compat / _lib_yaml_strict live in scripts/tools/ (#3579).
sys.path.append(os.path.join(os.path.dirname(os.path.realpath(__file__)), os.pardir, "tools"))

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / ".pre-commit-config.yaml"
LEDGER = REPO / "tests" / "lint" / "precommit-ci-ledger.yaml"
CI_WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"
HOOK_CALL = re.compile(r"pre-commit run\s+([^\s;&|()<>-][^\s;&|()<>]*)")
# What may follow `||` without swallowing the rc: a nonzero exit, or false.
KEEPS_RC = re.compile(r"\s*(?:exit\s+(?:[1-9]\d*|\$\S+)|false)(?:\s|;|$)")
TRAILING_COMMENT = re.compile(r"(^|\s)#.*$")
AUTO_STAGES = {"pre-commit", "commit"}
GATED_STAGES = AUTO_STAGES | {"manual"}
EXIT_FAILED = 1
EXIT_INPUT = 2


class InputError(Exception):
    """A file this selection is computed from is missing or malformed."""


def _yaml(path: Path):
    import yaml  # noqa: PLC0415  (the Lint job installs pyyaml; --help needs nothing)
    import _lib_yaml_strict  # noqa: PLC0415  (a repeated key is an error, #4111)

    try:
        return _lib_yaml_strict.strict_safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise InputError(f"{path.relative_to(REPO)}: {exc}") from exc


def _shell_lines(script: str) -> list[str]:
    """Logical lines of a `run:` script: comment lines dropped, trailing-`\\`
    continuations joined (a comment line ends at its newline), trailing
    `# ...` cut."""
    out, buf = [], ""
    for raw in script.splitlines():
        line = raw.rstrip("\r")
        if not buf and line.lstrip().startswith("#"):
            continue
        trailing = len(line) - len(line.rstrip("\\"))
        if trailing % 2:
            buf += line[:-1] + " "
            continue
        out.append(TRAILING_COMMENT.sub("", buf + line))
        buf = ""
    if buf:
        out.append(TRAILING_COMMENT.sub("", buf))
    return out


def _may_skip_or_swallow(block) -> bool:
    """A job or step whose failure need not fail the run: `if:` or a truthy
    `continue-on-error:` (an expression string counts as truthy)."""
    return isinstance(block, dict) and (
        "if" in block or block.get("continue-on-error") not in (None, False))


def softened(line: str, end: int) -> bool:
    """True when a `||` after position `end` of the logical line swallows the
    rc of the command ending there (`|| true`, `|| :`, `|| echo`, …). Only the
    and-or list the call belongs to is read: a `;` ends it, so in
    `pre-commit run a; b || true` the call to a still fails the step."""
    rest = line[end:].split(";", 1)[0]
    return any(not KEEPS_RC.match(tail) for tail in rest.split("||")[1:])


def called_by_id(workflows) -> set[str]:
    """Hook ids a workflow step ENFORCES by id (see the module docstring).
    PURE: {file name: parsed workflow}."""
    ids = set()
    for name, wf in workflows.items():
        if not isinstance(wf, dict) or not isinstance(wf.get("jobs"), dict):
            raise InputError(f"{name}: not a workflow mapping with `jobs:`")
        for job in wf["jobs"].values():
            if _may_skip_or_swallow(job):
                continue
            for step in (job or {}).get("steps") or []:
                if _may_skip_or_swallow(step):
                    continue
                for line in _shell_lines(str(step.get("run") or "")):
                    ids.update(m.group(1) for m in HOOK_CALL.finditer(line)
                               if not softened(line, m.end()))
    return ids


def _workflows() -> dict:
    """The workflows whose by-id calls take a hook out of Lint: ci.yml only."""
    return {CI_WORKFLOW.name: _yaml(CI_WORKFLOW)}


def select(config, ledger, by_id=frozenset()) -> list[tuple[str, bool]]:
    """[(hook id, manual-only)] the Lint job runs, in config order. PURE."""
    if not isinstance(config, dict) or not isinstance(config.get("repos"), list):
        raise InputError(".pre-commit-config.yaml has no `repos:` list")
    if not isinstance(ledger, dict) or not isinstance(ledger.get("hooks"), list):
        raise InputError("precommit-ci-ledger.yaml has no `hooks:` list")
    accounted = set()
    for entry in ledger["hooks"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise InputError(f"precommit-ci-ledger.yaml: entry without an id: {entry!r}")
        accounted.add(entry["id"])
    default = config.get("default_stages")
    out, seen = [], set()
    for repo in config["repos"]:
        for hook in repo.get("hooks") or []:
            hid = hook["id"]
            stages = hook.get("stages", default)
            if stages is not None and not GATED_STAGES & set(stages):
                continue
            if hid in accounted or hid in by_id or hid in seen:
                continue
            seen.add(hid)
            out.append((hid, stages is not None and not AUTO_STAGES & set(stages)))
    if not out:
        raise InputError("no hook selected — every gated hook is in the ledger?")
    return out


def command(hook_id: str, manual: bool) -> list[str]:
    return ["pre-commit", "run", hook_id, *(["--hook-stage", "manual"] if manual else []),
            "--all-files"]


def run(selected: list[tuple[str, bool]]) -> int:
    import _lib_compat  # noqa: PLC0415  (the hooks' output goes through the output filter, #4626)

    failed = []
    for hook_id, manual in selected:
        cmd = command(hook_id, manual)
        print(f"=== {' '.join(cmd)}", flush=True)
        start = time.monotonic()
        # A hook may run for minutes (helm render, go builds): no timeout
        # here; the job's timeout-minutes bounds the whole step.
        rc = _lib_compat.relay_child(cmd)
        took = time.monotonic() - start
        if rc != 0:
            failed.append((hook_id, rc))
            # The one way a workflow command gets past the output filter
            # (#4626); a plain line anywhere but GitHub Actions.
            _lib_compat.workflow_command(
                "error", f"pre-commit hook {hook_id} failed (rc {rc}, {took:.0f}s)")
            sys.stdout.flush()
    print(f"{len(selected) - len(failed)}/{len(selected)} hooks passed")
    for hook_id, rc in failed:
        print(f"  red: {hook_id} (rc {rc})")
    return EXIT_FAILED if failed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--list", action="store_true", help="print the selection and exit")
    args = ap.parse_args(argv)
    os.chdir(REPO)  # pre-commit reads the config from the working directory
    try:
        selected = select(_yaml(CONFIG), _yaml(LEDGER), called_by_id(_workflows()))
    except InputError as exc:
        print(f"ci_lint_hooks: {exc}", file=sys.stderr)
        return EXIT_INPUT
    if args.list:
        for hook_id, manual in selected:
            print(f"{hook_id} --hook-stage manual" if manual else hook_id)
        return 0
    return run(selected)


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
