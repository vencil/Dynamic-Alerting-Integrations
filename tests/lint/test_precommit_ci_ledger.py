"""Every auto- and manual-stage pre-commit hook must declare where CI runs it
(#2694; manual stage since #5021 B2).

A hook the CI never runs is enforced only where a contributor's local hook
happens to fire. #2644 inventoried the hooks no workflow names and classified
each one by hand; this module turns that one-off inventory into a rule that a
NEW hook has to satisfy too. An auto-stage hook in `.pre-commit-config.yaml`
must either

  * be called BY ID — `pre-commit run <id> ...` — in a step's `run:` script
    under `.github/workflows/`, or
  * have an entry in `tests/lint/precommit-ci-ledger.yaml` naming its CI
    execution point: (a) another job, (b) pytest node ids, or `exempt` + why.

⛔ Manual-stage hooks are in scope too (#5021 B2). A manual hook is the one a
reader most easily mistakes for a gate — it sits in the same file, with the
same `--ci` flag — yet nothing runs it unless someone types
`--hook-stage manual`: `orphan-doc-check` sat there red (11 orphans) with no
CI or make entry point. A by-id call for a manual hook must carry
`--hook-stage manual` to run at all; the call is matched by id either way,
and a by-id call of a manual-only hook that lacks the flag on its (logical)
line is its own violation — without it `pre-commit run` looks for the hook at
the `pre-commit` stage and runs nothing (#5021 PR-3).

And the ledger may not rot: an entry must name a hook that still exists, is
still auto-stage, is NOT already called by id (the entry would be dead weight),
and whose evidence resolves — the workflow file has that job, every pytest
file exists and every `::Name` in a node id is in that file's AST.

⛔ Workflows are PARSED, never grepped: `ci.yml` comments name hook ids. Each
step's `run:` goes through the shared `_logical_shell_lines` (comment lines
dropped, continuations joined — imported via `tests/_ci_lint_wiring.py`, not
re-implemented), then a trailing `# ...` comment is cut and
`pre-commit run\\s+([^\\s-][^\\s]*)` names the hook. The first-character class
skips flags, so `pre-commit run --all-files` names nothing.

"Auto stage" follows pre-commit's own resolution: the hook's `stages:`, else
the top-level `default_stages:`, else every stage. A hook is auto when the
result contains `pre-commit` (or the legacy alias `commit`).

⛔ A by-id call must also be able to RUN (#5037): an earlier step of the same
job has to install the `pre-commit` package (`INSTALLS_PRE_COMMIT`). #5035 put
`pre-commit run ci-lock-check` in `lint-rule-packs`, a job that never installs
it; the ledger was satisfied and CI failed with rc 127. Only a `run:` install
earns credit — a `uses:` action or a container image that ships pre-commit is
not read, so such a job fails here until this check learns that shape.

⛔ Fail-closed: a ledger that does not parse, or whose shape is off (unknown
key or category, missing evidence, duplicate id), raises `LedgerError` instead
of being read as "no entries". A workflow that is not a mapping raises too.

⛔ A by-id call counts only when it ENFORCES (#5021 PR-5b): its job and step
have no `if:` and no truthy `continue-on-error:`, and no rc-swallowing `||`
(`|| true`, `|| :`; `|| exit <n>` and `|| false` keep the rc) follows it in
its `;`-delimited command list. A call that may be skipped or swallowed is no
execution point, so the hook still needs the Lint job or a ledger entry.

⚠️ What this does NOT measure: that the (a) job or the (b) tests still RED on
a violation the hook rejects (measured once per entry when #2644 planted one),
that an (a) job is unconditional, or the rarer ways a by-id call stops being a
gate — `set +e`, a `shell:` override, a shell function or `trap`
(`tests/_ci_lint_wiring.py` pins those for the hooks listed in
`tests/lint/test_ci_lint_hook_entries.py`).
"""
from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from pathlib import Path

import pytest
import yaml

from _ci_lint_wiring import _logical_shell_lines, expand_lint_runner
from _pysource import parse_py
from _tree import REPO_ROOT, repo_files

PRECOMMIT_CONFIG = REPO_ROOT / ".pre-commit-config.yaml"
LEDGER = REPO_ROOT / "tests" / "lint" / "precommit-ci-ledger.yaml"
WORKFLOW_DIR = ".github/workflows"

HOOK_CALL = re.compile(r"pre-commit run\s+([^\s;&|()<>-][^\s;&|()<>]*)")
# What may follow `||` without swallowing the rc: a nonzero exit, or false.
KEEPS_RC = re.compile(r"\s*(?:exit\s+(?:[1-9]\d*|\$\S+)|false)(?:\s|;|$)")
MANUAL_STAGE_FLAG = re.compile(r"--hook-stage(?:=|\s+)manual(?=[\s;&|)]|$)")
# One command of a compound line: a flag on the NEXT command does not count.
SHELL_SEPARATOR = re.compile(r"&&|\|\||[;|&]")
TRAILING_COMMENT = re.compile(r"(^|\s)#.*$")
# An install command (pip / pip3 / python -m pip / pipx / uv pip / uv tool)
# naming the `pre-commit` package itself — not `pre-commit-hooks`, not a call.
INSTALLS_PRE_COMMIT = re.compile(
    r"(?:\bpip3?|\bpipx|\buv\s+pip|\buv\s+tool)\s+install\b.*"
    r"(?<![\w.-])pre-commit(?![\w-])")
AUTO_STAGES = {"pre-commit", "commit"}
# Stages whose hooks need a CI execution point: auto, plus `manual` (#5021 B2).
GATED_STAGES = AUTO_STAGES | {"manual"}

EVIDENCE_KEYS = {
    "a": {"workflow", "job", "note"},
    "b": {"pytest"},
    "exempt": {"reason"},
}


class LedgerError(ValueError):
    """The ledger cannot be read as a ledger. Never treated as 'empty'."""


# ── pure functions (fed synthetic input by the table tests below) ────────────


def auto_stage_hooks(config: Mapping) -> list[str]:
    """Ids of the hooks pre-commit runs at the `pre-commit` stage."""
    default = config.get("default_stages")
    out = []
    for repo in config.get("repos") or []:
        for hook in repo.get("hooks") or []:
            stages = hook.get("stages", default)
            if stages is None or AUTO_STAGES & set(stages):
                out.append(hook["id"])
    return out


def gated_hooks(config: Mapping) -> list[str]:
    """Ids of the hooks that need a CI execution point: auto or manual stage."""
    default = config.get("default_stages")
    out = []
    for repo in config.get("repos") or []:
        for hook in repo.get("hooks") or []:
            stages = hook.get("stages", default)
            if stages is None or GATED_STAGES & set(stages):
                out.append(hook["id"])
    return out


def all_hooks(config: Mapping) -> set[str]:
    return {h["id"] for r in config.get("repos") or [] for h in r.get("hooks") or []}


def manual_only_hooks(config: Mapping) -> set[str]:
    """Ids of the hooks that run ONLY when `--hook-stage manual` is passed."""
    default = config.get("default_stages")
    out = set()
    for repo in config.get("repos") or []:
        for hook in repo.get("hooks") or []:
            stages = hook.get("stages", default)
            if stages is not None and "manual" in stages and not AUTO_STAGES & set(stages):
                out.add(hook["id"])
    return out


def _by_id_calls(workflows: Mapping[str, object]):
    """(hook id, "<workflow>::<job>", command) per by-id `pre-commit run`.

    The command is the piece of the logical line between shell separators, so
    a stage flag is credited only to the call it belongs to."""
    for name, workflow in sorted(workflows.items()):
        if not isinstance(workflow, Mapping) or not isinstance(
                workflow.get("jobs"), Mapping):
            raise LedgerError(f"{name}: not a workflow mapping with `jobs:`")
        for job_id, job in workflow["jobs"].items():
            for step in (job or {}).get("steps") or []:
                for line in _logical_shell_lines(str(step.get("run") or "")):
                    line = TRAILING_COMMENT.sub("", line)
                    for segment in SHELL_SEPARATOR.split(line):
                        for match in HOOK_CALL.finditer(segment):
                            yield match.group(1), f"{name}::{job_id}", segment


def calls_before_precommit_install(workflows: Mapping[str, object]) -> list[str]:
    """One message per by-id call in a job that has not installed pre-commit yet.

    Credit goes only to an EARLIER step of the same job whose `run:` has an
    install command naming the `pre-commit` package (see `INSTALLS_PRE_COMMIT`);
    a later step, another job, a `uses:` action or a container image earns none
    (#5037)."""
    out = []
    for name, workflow in sorted(workflows.items()):
        if not isinstance(workflow, Mapping) or not isinstance(
                workflow.get("jobs"), Mapping):
            raise LedgerError(f"{name}: not a workflow mapping with `jobs:`")
        for job_id, job in workflow["jobs"].items():
            installed = False
            for step in (job or {}).get("steps") or []:
                for line in _logical_shell_lines(str(step.get("run") or "")):
                    line = TRAILING_COMMENT.sub("", line)
                    for segment in SHELL_SEPARATOR.split(line):
                        for match in HOOK_CALL.finditer(segment):
                            if not installed:
                                out.append(
                                    f"{match.group(1)}: called in {name}::{job_id} "
                                    f"before any step of that job installs pre-commit "
                                    f"— the call fails with `pre-commit: command not "
                                    f"found` (rc 127)")
                        if INSTALLS_PRE_COMMIT.search(segment):
                            installed = True
    return out


def _may_skip_or_swallow(block: object) -> bool:
    """A job or step whose failure need not fail the run: `if:`, or a truthy
    `continue-on-error:` (an expression string counts as truthy)."""
    return isinstance(block, Mapping) and (
        "if" in block or block.get("continue-on-error") not in (None, False))


def _swallowed(line: str, end: int) -> bool:
    """A `||` after the call, within its `;`-delimited and-or list, whose
    right side is not `exit <nonzero>` / `false` swallows the call's rc."""
    rest = line[end:].split(";", 1)[0]
    return any(not KEEPS_RC.match(tail) for tail in rest.split("||")[1:])


def hooks_called_by_id(workflows: Mapping[str, object]) -> dict[str, list[str]]:
    """hook id -> ["<workflow>::<job>", ...] for every by-id `pre-commit run`
    that ENFORCES the hook (#5021 PR-5b): neither its job nor its step has
    `if:` or a truthy `continue-on-error:`, and no rc-swallowing `||` follows
    it (`|| true`, `|| :`). A call that only might run is no execution point.
    scripts/ops/ci_lint_hooks.py reads ci.yml the same way
    (tests/ops/test_ci_lint_hooks.py pins the two readings together)."""
    called: dict[str, list[str]] = {}
    for name, workflow in sorted(workflows.items()):
        if not isinstance(workflow, Mapping) or not isinstance(
                workflow.get("jobs"), Mapping):
            raise LedgerError(f"{name}: not a workflow mapping with `jobs:`")
        for job_id, job in workflow["jobs"].items():
            if _may_skip_or_swallow(job):
                continue
            for step in (job or {}).get("steps") or []:
                if _may_skip_or_swallow(step):
                    continue
                for line in _logical_shell_lines(str(step.get("run") or "")):
                    line = TRAILING_COMMENT.sub("", line)
                    for match in HOOK_CALL.finditer(line):
                        if not _swallowed(line, match.end()):
                            called.setdefault(match.group(1), []).append(
                                f"{name}::{job_id}")
    return called


def manual_calls_without_stage(config: Mapping,
                               workflows: Mapping[str, object]) -> list[str]:
    """One message per by-id call of a manual-only hook missing the flag."""
    manual = manual_only_hooks(config)
    return [
        f"{hook_id}: manual-stage hook called in {where} without "
        f"`--hook-stage manual` — that call runs nothing"
        for hook_id, where, line in _by_id_calls(workflows)
        if hook_id in manual and not MANUAL_STAGE_FLAG.search(line)
    ]


def _nonempty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def parse_ledger(text: str) -> dict[str, dict]:
    """hook id -> entry. Raises LedgerError on anything but the exact shape."""
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise LedgerError(f"ledger is not valid YAML: {exc}") from exc
    if not isinstance(doc, dict) or set(doc) != {"hooks"}:
        raise LedgerError("ledger must be a mapping with exactly one key, `hooks`")
    if not isinstance(doc["hooks"], list) or not doc["hooks"]:
        raise LedgerError("`hooks` must be a non-empty list")
    entries: dict[str, dict] = {}
    for i, entry in enumerate(doc["hooks"]):
        where = f"hooks[{i}]"
        if not isinstance(entry, dict) or set(entry) != {"id", "category", "evidence"}:
            raise LedgerError(f"{where}: keys must be exactly id, category, evidence")
        hook_id, category, evidence = entry["id"], entry["category"], entry["evidence"]
        if not _nonempty_str(hook_id):
            raise LedgerError(f"{where}: `id` must be a non-empty string")
        where = f"{where} ({hook_id})"
        if hook_id in entries:
            raise LedgerError(f"{where}: duplicate id")
        if category not in EVIDENCE_KEYS:
            raise LedgerError(
                f"{where}: category {category!r} is not one of {sorted(EVIDENCE_KEYS)}")
        if not isinstance(evidence, dict) or set(evidence) != EVIDENCE_KEYS[category]:
            raise LedgerError(
                f"{where}: category {category} needs evidence keys exactly "
                f"{sorted(EVIDENCE_KEYS[category])}")
        if category == "b":
            ids = evidence["pytest"]
            if not isinstance(ids, list) or not ids or not all(map(_nonempty_str, ids)):
                raise LedgerError(f"{where}: `pytest` must be a non-empty list of node ids")
        elif not all(_nonempty_str(v) for v in evidence.values()):
            raise LedgerError(f"{where}: every evidence value must be a non-empty string")
        entries[hook_id] = entry
    return entries


def _repo_path(root: Path, rel: str) -> Path | None:
    """`root/rel` if `rel` is a plain relative path inside `root`, else None."""
    if Path(rel).is_absolute() or ".." in Path(rel).parts:
        return None
    return root / rel


def workflow_job_problem(root: Path, workflow: str, job: str) -> str | None:
    path = _repo_path(root, workflow)
    if path is None or not path.is_file():
        return f"workflow file {workflow!r} does not exist"
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return f"workflow file {workflow!r} does not parse: {exc}"
    jobs = doc.get("jobs") if isinstance(doc, dict) else None
    if not isinstance(jobs, dict):
        return f"workflow file {workflow!r} has no `jobs:` mapping"
    if job not in jobs:
        return f"workflow {workflow!r} has no job {job!r} (jobs: {sorted(jobs)})"
    return None


def node_id_problem(root: Path, node_id: str) -> str | None:
    """Why `node_id` does not resolve, or None. `[param]` suffixes are ignored."""
    file_part, *names = node_id.split("::")
    path = _repo_path(root, file_part)
    if path is None or path.suffix != ".py" or not path.is_file():
        return f"pytest file {file_part!r} does not exist"
    body: list[ast.stmt] = parse_py(path).body
    for depth, raw in enumerate(names):
        name = raw.split("[", 1)[0]
        found = next((n for n in body if isinstance(
            n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name == name), None)
        if found is None:
            scope = file_part if depth == 0 else "::".join([file_part, *names[:depth]])
            return f"{scope} has no {name!r}"
        body = found.body if isinstance(found, ast.ClassDef) else []
    return None


def ledger_violations(config: Mapping, workflows: Mapping[str, object],
                      ledger: Mapping[str, dict], root: Path) -> list[str]:
    """Every way the config / workflows / ledger disagree, each naming a hook."""
    gated = gated_hooks(config)
    gated_set, every = set(gated), all_hooks(config)
    called = hooks_called_by_id(workflows)
    out = manual_calls_without_stage(config, workflows)
    out += calls_before_precommit_install(workflows)
    for hook_id in gated:
        if hook_id not in called and hook_id not in ledger:
            out.append(
                f"{hook_id}: auto/manual-stage hook has no CI execution point — call it "
                f"by id (`pre-commit run {hook_id} --all-files`, plus "
                f"`--hook-stage manual` for a manual hook) in a workflow, "
                f"or add it to {LEDGER.relative_to(REPO_ROOT).as_posix()}")
    for hook_id, entry in ledger.items():
        if hook_id not in every:
            out.append(f"{hook_id}: in the ledger but not in .pre-commit-config.yaml "
                       "— remove the entry")
            continue
        if hook_id not in gated_set:
            out.append(f"{hook_id}: in the ledger but neither an auto- nor a manual-stage hook "
                       "— remove the entry")
            continue
        if hook_id in called:
            out.append(f"{hook_id}: in the ledger but already called by id in "
                       f"{sorted(set(called[hook_id]))} — remove the entry")
            continue
        evidence = entry["evidence"]
        if entry["category"] == "a":
            problem = workflow_job_problem(root, evidence["workflow"], evidence["job"])
            if problem:
                out.append(f"{hook_id}: (a) evidence does not resolve: {problem}")
        elif entry["category"] == "b":
            for node_id in evidence["pytest"]:
                problem = node_id_problem(root, node_id)
                if problem:
                    out.append(f"{hook_id}: (b) evidence {node_id!r} does not "
                               f"resolve: {problem}")
    return out


# ── the real repository ──────────────────────────────────────────────────────


def _real_workflows() -> dict[str, object]:
    files = [p for p in repo_files(".yml", ".yaml")
             if p.parent.relative_to(REPO_ROOT).as_posix() == WORKFLOW_DIR]
    # The Lint job's runner line stands for the by-id calls it makes (#5021 PR-4).
    return expand_lint_runner(
        {p.name: yaml.safe_load(p.read_text(encoding="utf-8")) for p in files})


def test_every_auto_hook_has_a_declared_ci_execution_point() -> None:
    config = yaml.safe_load(PRECOMMIT_CONFIG.read_text(encoding="utf-8"))
    workflows = _real_workflows()
    ledger = parse_ledger(LEDGER.read_text(encoding="utf-8"))
    # Anti-vacuity: an empty side would make every loop above pass by
    # examining nothing.
    assert auto_stage_hooks(config), "no auto-stage hooks parsed"
    assert set(gated_hooks(config)) - set(auto_stage_hooks(config)), (
        "no manual-stage hook parsed — the manual half examines nothing")
    assert hooks_called_by_id(workflows), "no by-id `pre-commit run` found in any workflow"
    violations = ledger_violations(config, workflows, ledger, REPO_ROOT)
    assert not violations, "\n".join(
        ["pre-commit hooks vs CI execution points (#2694):", *violations])


def test_coverage_doc_lists_exactly_the_manual_hooks() -> None:
    """hook-vs-skill-coverage.md §4 tells people which hooks they must run by
    hand; a manual hook missing there reads as "commit checks it"."""
    doc = (REPO_ROOT / "docs/internal/hook-vs-skill-coverage.md").read_text(encoding="utf-8")
    section = doc.split("\n## 4. ", 1)[1].split("\n## ", 1)[0]
    listed = set(re.findall(r"^\| `([\w-]+)` \|", section, re.MULTILINE))
    config = yaml.safe_load(PRECOMMIT_CONFIG.read_text(encoding="utf-8"))
    assert listed == manual_only_hooks(config)


# ── synthetic red / green table ──────────────────────────────────────────────


def _cfg(*hooks: dict, default_stages: list[str] | None = None) -> dict:
    cfg: dict = {"repos": [{"repo": "local", "hooks": list(hooks)}]}
    if default_stages is not None:
        cfg["default_stages"] = default_stages
    return cfg


INSTALL = "pip install pre-commit pyyaml -c requirements/ci-constraints.txt"


def _wf(*runs: str, job: str = "lint") -> dict:
    """One job whose first step installs pre-commit, then one step per run."""
    return {"jobs": {job: {"steps": [{"run": r} for r in (INSTALL, *runs)]}}}


def _jobs(**jobs: list[dict]) -> dict:
    """A workflow with the given steps per job, installing nothing implicitly."""
    return {"jobs": {job_id: {"steps": steps} for job_id, steps in jobs.items()}}


def _tree(tmp_path: Path) -> Path:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_probe.py").write_text(
        "class TestProbe:\n    def test_inner(self):\n        pass\n\n"
        "def test_top():\n    pass\n", encoding="utf-8")
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "probe.yml").write_text(
        yaml.safe_dump({"jobs": {"probe-job": {"steps": [{"run": "true"}]}}}),
        encoding="utf-8")
    return tmp_path


def _a(hook: str, job: str = "probe-job",
       workflow: str = ".github/workflows/probe.yml") -> dict:
    return {"id": hook, "category": "a",
            "evidence": {"workflow": workflow, "job": job, "note": "n"}}


def _b(hook: str, *node_ids: str) -> dict:
    return {"id": hook, "category": "b", "evidence": {"pytest": list(node_ids)}}


def _x(hook: str) -> dict:
    return {"id": hook, "category": "exempt", "evidence": {"reason": "r"}}


GREEN_LEDGER = [
    _a("by-job"),
    _b("by-test", "tests/test_probe.py", "tests/test_probe.py::test_top",
       "tests/test_probe.py::TestProbe::test_inner[param-1]"),
    _x("by-nothing"),
]
GREEN_HOOKS = [{"id": "called"}, {"id": "by-job"}, {"id": "by-test"},
               {"id": "by-nothing"}, {"id": "manual-called", "stages": ["manual"]},
               {"id": "push-only", "stages": ["pre-push"]}]
GREEN_WORKFLOWS = {"ci.yml": _wf("pre-commit run called --all-files",
                                 "pre-commit run manual-called --hook-stage manual --all-files",
                                 "pre-commit run manual-called --hook-stage manual; echo done",
                                 "# pre-commit run push-only --all-files",
                                 "pre-commit run --all-files")}


def test_synthetic_green(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    ledger = parse_ledger(yaml.safe_dump({"hooks": GREEN_LEDGER}))
    assert ledger_violations(_cfg(*GREEN_HOOKS), GREEN_WORKFLOWS, ledger, root) == []


@pytest.mark.parametrize("hooks, workflows, entries, culprit, fragment", [
    pytest.param([*GREEN_HOOKS, {"id": "new-hook"}], GREEN_WORKFLOWS, GREEN_LEDGER,
                 "new-hook", "no CI execution point", id="unregistered-auto-hook"),
    pytest.param(GREEN_HOOKS, {"ci.yml": _wf("# pre-commit run called --all-files")},
                 GREEN_LEDGER, "called", "no CI execution point",
                 id="commented-call-does-not-count"),
    pytest.param(GREEN_HOOKS, {"ci.yml": _wf("true  # pre-commit run called")},
                 GREEN_LEDGER, "called", "no CI execution point",
                 id="trailing-comment-call-does-not-count"),
    pytest.param(GREEN_HOOKS, GREEN_WORKFLOWS, [*GREEN_LEDGER, _x("gone")],
                 "gone", "not in .pre-commit-config.yaml", id="ledger-hook-removed"),
    pytest.param([*GREEN_HOOKS, {"id": "new-manual", "stages": ["manual"]}],
                 GREEN_WORKFLOWS, GREEN_LEDGER, "new-manual", "no CI execution point",
                 id="unregistered-manual-hook"),
    pytest.param(GREEN_HOOKS,
                 {"ci.yml": _wf("pre-commit run called --all-files",
                                "pre-commit run manual-called --all-files")},
                 GREEN_LEDGER, "manual-called", "without `--hook-stage manual`",
                 id="manual-hook-called-without-stage-flag"),
    pytest.param(GREEN_HOOKS,
                 {"ci.yml": _wf("pre-commit run called --all-files",
                                "pre-commit run manual-called --all-files  # --hook-stage manual")},
                 GREEN_LEDGER, "manual-called", "without `--hook-stage manual`",
                 id="stage-flag-in-a-comment-does-not-count"),
    pytest.param(GREEN_HOOKS,
                 {"ci.yml": _wf("pre-commit run called --all-files",
                                "pre-commit run manual-called --all-files && "
                                "pre-commit run manual-called --hook-stage manual --all-files")},
                 GREEN_LEDGER, "manual-called", "without `--hook-stage manual`",
                 id="stage-flag-on-the-next-command-does-not-count"),
    pytest.param(GREEN_HOOKS, GREEN_WORKFLOWS, [*GREEN_LEDGER, _x("push-only")],
                 "push-only", "neither an auto- nor a manual-stage hook",
                 id="ledger-hook-not-gated"),
    pytest.param(GREEN_HOOKS, GREEN_WORKFLOWS, [*GREEN_LEDGER, _x("called")],
                 "called", "already called by id", id="ledger-hook-also-called"),
    pytest.param(GREEN_HOOKS, GREEN_WORKFLOWS,
                 [_a("by-job", job="no-such-job"), *GREEN_LEDGER[1:]],
                 "by-job", "has no job 'no-such-job'", id="a-job-missing"),
    pytest.param(GREEN_HOOKS, GREEN_WORKFLOWS,
                 [_a("by-job", workflow=".github/workflows/nope.yml"),
                  *GREEN_LEDGER[1:]],
                 "by-job", "does not exist", id="a-workflow-missing"),
    pytest.param(GREEN_HOOKS, GREEN_WORKFLOWS,
                 [GREEN_LEDGER[0], _b("by-test", "tests/test_nope.py"), GREEN_LEDGER[2]],
                 "by-test", "does not exist", id="b-file-missing"),
    pytest.param(GREEN_HOOKS, GREEN_WORKFLOWS,
                 [GREEN_LEDGER[0], _b("by-test", "tests/test_probe.py::test_nope"),
                  GREEN_LEDGER[2]],
                 "by-test", "has no 'test_nope'", id="b-function-missing"),
    pytest.param(GREEN_HOOKS, GREEN_WORKFLOWS,
                 [GREEN_LEDGER[0],
                  _b("by-test", "tests/test_probe.py::TestProbe::test_nope"),
                  GREEN_LEDGER[2]],
                 "by-test", "TestProbe has no 'test_nope'", id="b-method-missing"),
    pytest.param(GREEN_HOOKS, GREEN_WORKFLOWS,
                 [GREEN_LEDGER[0], _b("by-test", "tests/test_probe.py::test_inner"),
                  GREEN_LEDGER[2]],
                 "by-test", "has no 'test_inner'", id="b-method-is-not-top-level"),
])
def test_synthetic_red(tmp_path: Path, hooks, workflows, entries, culprit,
                       fragment) -> None:
    root = _tree(tmp_path)
    ledger = parse_ledger(yaml.safe_dump({"hooks": entries}))
    violations = ledger_violations(_cfg(*hooks), workflows, ledger, root)
    named = [v for v in violations if v.startswith(f"{culprit}:")]
    assert named and any(fragment in v for v in named), violations


CALL = {"run": "pre-commit run called --all-files"}


@pytest.mark.parametrize("workflow", [
    pytest.param(_jobs(lint=[{"run": INSTALL}, CALL]), id="pip-install"),
    pytest.param(_jobs(lint=[{"run": "python -m pip install -c c.txt pre-commit"}, CALL]),
                 id="python-m-pip"),
    pytest.param(_jobs(lint=[{"run": "pipx install 'pre-commit==4.0.1'"}, CALL]),
                 id="pipx-pinned"),
    pytest.param(_jobs(lint=[{"run": "uv tool install pre-commit"}, CALL]), id="uv-tool"),
    pytest.param(_jobs(lint=[{"run": "pip install pre-commit && "
                                     "pre-commit run called --all-files"}]),
                 id="install-earlier-on-the-same-line"),
])
def test_precommit_installed_before_call_green(workflow: dict) -> None:
    assert calls_before_precommit_install({"ci.yml": workflow}) == []


@pytest.mark.parametrize("workflow", [
    # #5035 (1f796775c): the step landed in `lint-rule-packs`, which sets up
    # Python and promtool but never pre-commit — CI said rc 127.
    pytest.param(_jobs(**{
        "lint": [{"run": INSTALL}, {"run": "pre-commit run other --all-files"}],
        "lint-rule-packs": [{"uses": "actions/setup-python@v5"},
                            {"name": "Install promtool",
                             "run": "bash scripts/ops/install-promtool.sh"},
                            CALL]}),
                 id="5035-call-in-a-job-without-pre-commit"),
    pytest.param(_jobs(lint=[CALL, {"run": INSTALL}]), id="install-after-call"),
    pytest.param(_jobs(lint=[{"run": "# pip install pre-commit"}, CALL]),
                 id="install-in-a-comment"),
    pytest.param(_jobs(lint=[{"run": "true  # pip install pre-commit"}, CALL]),
                 id="install-in-a-trailing-comment"),
    pytest.param(_jobs(lint=[{"run": "pip install pre-commit-hooks"}, CALL]),
                 id="installs-another-package"),
    pytest.param(_jobs(lint=[{"run": "echo pre-commit"}, CALL]),
                 id="names-pre-commit-without-installing"),
    pytest.param(_jobs(lint=[{"uses": "./.github/actions/setup-precommit"}, CALL]),
                 id="uses-action-earns-no-credit"),
])
def test_precommit_installed_before_call_red(workflow: dict) -> None:
    violations = calls_before_precommit_install({"ci.yml": workflow})
    assert any(v.startswith("called:") and "installs pre-commit" in v
               for v in violations), violations


def test_install_check_reaches_ledger_violations(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    ledger = parse_ledger(yaml.safe_dump({"hooks": GREEN_LEDGER}))
    workflows = {**GREEN_WORKFLOWS,
                 "other.yml": _jobs(bare=[CALL])}
    violations = ledger_violations(_cfg(*GREEN_HOOKS), workflows, ledger, root)
    assert violations == [
        "called: called in other.yml::bare before any step of that job installs "
        "pre-commit — the call fails with `pre-commit: command not found` (rc 127)"]


@pytest.mark.parametrize("hook, default_stages, auto", [
    pytest.param({"id": "h"}, None, True, id="no-stages-anywhere-is-every-stage"),
    pytest.param({"id": "h"}, ["pre-commit"], True, id="default-pre-commit"),
    pytest.param({"id": "h"}, ["manual"], False, id="default-manual-silences"),
    pytest.param({"id": "h", "stages": ["pre-commit"]}, ["manual"], True,
                 id="hook-stages-override-default"),
    pytest.param({"id": "h", "stages": ["commit"]}, None, True, id="legacy-commit-alias"),
    pytest.param({"id": "h", "stages": ["pre-push"]}, None, False, id="pre-push-only"),
])
def test_auto_stage_resolution(hook: dict, default_stages, auto: bool) -> None:
    assert (auto_stage_hooks(_cfg(hook, default_stages=default_stages)) == ["h"]) is auto


@pytest.mark.parametrize("text", [
    pytest.param("hooks: [\n", id="invalid-yaml"),
    pytest.param("", id="empty-file"),
    pytest.param("- id: x\n", id="top-level-list"),
    pytest.param("hooks: []\n", id="no-entries"),
    pytest.param("hooks: []\nextra: 1\n", id="extra-top-key"),
    pytest.param(yaml.safe_dump({"hooks": [{"id": "x", "category": "c",
                                           "evidence": {"reason": "r"}}]}),
                 id="unknown-category"),
    pytest.param(yaml.safe_dump({"hooks": [{"id": "x", "category": "a",
                                           "evidence": {"workflow": "w"}}]}),
                 id="a-missing-job"),
    pytest.param(yaml.safe_dump({"hooks": [{"id": "x", "category": "b",
                                           "evidence": {"pytest": []}}]}),
                 id="b-empty-node-ids"),
    pytest.param(yaml.safe_dump({"hooks": [{"id": "x", "category": "exempt",
                                           "evidence": {"reason": "  "}}]}),
                 id="exempt-blank-reason"),
    pytest.param(yaml.safe_dump({"hooks": [{"id": "x", "category": "exempt"}]}),
                 id="missing-evidence"),
    pytest.param(yaml.safe_dump({"hooks": [_x("x"), _x("x")]}), id="duplicate-id"),
])
def test_malformed_ledger_fails_closed(text: str) -> None:
    with pytest.raises(LedgerError):
        parse_ledger(text)


def test_non_mapping_workflow_fails_closed() -> None:
    with pytest.raises(LedgerError):
        hooks_called_by_id({"broken.yml": ["not", "a", "workflow"]})
