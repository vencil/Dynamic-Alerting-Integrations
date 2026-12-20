#!/usr/bin/env python3
"""Behavioural twin for ``scripts/tools/lint/e2e_spec_lint.sh`` (A-13, #1428).

WHY THIS FILE EXISTS
--------------------
#1428 collapsed three copies of the A-13 lint command into one script. That
removes the drift, and replaces it with a single point of failure — which was
measured, not theorised: a blind review replaced the script's final
``exec npm run --silent lint`` with ``exit 0`` and everything stayed green.
The hook passed, the whole test suite passed, and an injected ``test.fixme()``
sailed through. Server side, the only thing looking at the file was
``shellcheck``, which grades syntax and had no opinion.

⛔ So the rule this file enforces is not "the script is correct" but "the
script cannot be disarmed silently", plus the thing that made the old
arrangement rot: nobody was checking that the callers still call it.
``make lint-e2e`` had no caller at all for two releases and no test noticed.

⛔ AND "still calls it" has to mean CALLS, not MENTIONS. The first version of
this file asserted `path in <string>`, and a blind review walked through it
six different ways, all green: ``run: echo bash …/e2e_spec_lint.sh``, a
Makefile recipe whose only reference was a comment, ``entry: bash -c ":" …``,
a hook with ``exclude: .*``, and — worst — ``if: false`` or
``continue-on-error: true`` on the job, which turns off the single server-side
execution point #1428 exists to add. Each assertion below therefore reads the
thing that decides whether the command RUNS, not whether the path appears.

HOW THE BEHAVIOURAL CASES WORK
------------------------------
The script derives the repo root from its own location, so pointing it at a
controlled tree means copying it into a throwaway one (the pattern
``tests/lint/test_mkdocs_strict_check.py`` uses for the same reason). That also
keeps the real ``tests/e2e`` out of it: a test that depended on whether this
checkout happens to have run ``npm ci`` would pass or fail for reasons that
have nothing to do with the script.

The cases are deliberately PAIRED. Two require a non-zero exit and one requires
a ZERO exit from a correctly set-up tree — without the last one, ``exit 1`` as
the script's entire body would satisfy this file, and a broken harness would
satisfy the other two (it did: see ``_BASH`` below).

WHAT IS NOT HERE ANY MORE (#1446)
---------------------------------
The links BELOW the script — ``package.json``'s ``lint``, eslint's ``ignores``
and ``files``, the rule's options — used to be pinned here by reading each
setting and asserting a property of it. Five rounds of blind review found a
new spelling around that each time, and each was proven the same way: inject
a ``test.fixme()``, run the real script, watch rc=0. That proof is now the test
— ``tests/lint/test_e2e_spec_lint_behaviour.py`` — and the column of readers
was deleted once every shape it held was shown to red the behavioural module.
What stays here is what the behavioural module cannot see: the three entry
points, the CI job's triggers and off-switches, the hook's file selection, and
the step that runs the behavioural module itself.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import pytest
import yaml

from _pysource import parse_py
from _precommit_selection import silencing_keys as _silencing_keys

_REPO_ROOT = Path(__file__).resolve().parents[2]

# Literal paths, not `/`-joined components: verify_diff.py builds its
# source→test map by scanning test files for literal path strings, so a split
# form would register this twin against nothing and editing the script would
# not select it.
_SCRIPT_REL = "scripts/tools/lint/e2e_spec_lint.sh"
_SCRIPT = _REPO_ROOT / "scripts/tools/lint/e2e_spec_lint.sh"
_PRECOMMIT_CONFIG = _REPO_ROOT / ".pre-commit-config.yaml"

# Resolve bash ONCE, to an absolute path, exactly as
# tests/lint/test_mkdocs_strict_check.py does. Passing the bare name "bash" to
# subprocess lets Windows resolve it through its own PATH, which on this host
# can find the WSL launcher at C:\Windows\System32\bash.exe: it identifies
# itself as /bin/bash, cannot see a `C:/…` path, and answers every invocation
# with exit 127 "No such file or directory". Measured while writing this file:
# 127 silently satisfies every "must fail" assertion here, so both non-zero
# cases were green against a script that had never run.
#
# ⛔ This line is NOT the protection, and an earlier version of this comment
# implied it was. `shutil.which` searches the same PATH the shell would, so a
# tree whose PATH lacks a POSIX bash resolves to that same launcher — a blind
# review reproduced it by removing mingw from PATH and took this file to 3
# failed with `assert 127 == 0`. What the absolute path buys is that the choice
# is made once and is printable. The thing that actually catches a bash which
# cannot run anything is the zero-exit case below, which is why it is not
# optional.
_BASH = shutil.which("bash")

# The shared GitHub-glob matcher. ⛔ Imported rather than reimplemented: a
# second copy of "does this path match that `paths:` entry" is a second answer,
# and the original already refuses to grade patterns outside the alphabet it
# models instead of guessing.
sys.path.insert(0, str(_REPO_ROOT / "tests" / "ops"))
from test_ci_path_filter_coverage import (  # noqa: E402
    _match_segments,
    reject_unmodelled_patterns,
)
from _workflow_steps import load_workflow  # noqa: E402
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)


def _hook() -> dict:
    """The `playwright-lint` hook, read off the real config."""
    cfg = yaml.safe_load(_PRECOMMIT_CONFIG.read_text(encoding="utf-8"))
    hooks = [
        hook
        for repo in cfg.get("repos") or []
        for hook in repo.get("hooks") or []
        if hook.get("id") == "playwright-lint"
    ]
    assert len(hooks) == 1, (
        f"expected exactly one `playwright-lint` hook, found {len(hooks)}. "
        "This twin pins that hook's contract; with zero or two of them it is "
        "pinning nothing."
    )
    return hooks[0]


def _precommit_config() -> dict:
    return yaml.safe_load(_PRECOMMIT_CONFIG.read_text(encoding="utf-8"))


def _make_commands(makefile_text: str, target: str) -> list[str]:
    """The COMMAND lines of a Makefile target — comments excluded.

    ⛔ Comments excluded because `lint-e2e` is five comment lines and one
    command, so an assertion that scans the whole recipe is satisfied by a
    comment that merely names the script. Measured: replacing the command with
    ``cd tests/e2e && npm run --silent lint`` and leaving a comment saying
    "originally scripts/tools/lint/e2e_spec_lint.sh" kept this file green —
    the precise regression its docstring claims to catch.
    """
    out: list[str] = []
    active = False
    for line in makefile_text.splitlines():
        if line.startswith(f"{target}:"):
            active = True
            continue
        if not active:
            continue
        if line.startswith("\t"):
            body = _strip_recipe_prefixes(line.lstrip("\t"))
            if not body.lstrip().startswith("#"):
                out.append(body)
        elif line.strip():
            break
    return out


def _strip_recipe_prefixes(body: str) -> str:
    """Drop the recipe prefixes that do not change failure semantics.

    ⛔ `-` is deliberately NOT among them, and this is the whole point of the
    function existing. Make's `-` prefix means "ignore the exit status of this
    line", so `-bash …/e2e_spec_lint.sh` runs the lint and throws the verdict
    away. An earlier version stripped it alongside `@` and `+`, which handed
    the caller a string indistinguishable from the honest invocation: measured
    against GNU Make 4.3, `@bash fail.sh` gives `make` rc=2 while `-bash`,
    `@-bash` and `-@bash` all give rc=0 — and every one of them reduced to the
    same `bash fail.sh` here. Leaving `-`
    attached makes it the head token of the argv, which no interpreter in
    `_invokes_script`'s set matches — so the line reads as "not an invocation"
    and the caller reds, which is the correct answer for a line whose result is
    discarded.

    `@` (do not echo) and `+` (run even under `make -n`) are dropped because
    neither touches the exit status.
    """
    while body[:1] in {"@", "+"}:
        body = body[1:]
    return body


_INTERPRETERS = {"bash", "sh", "/bin/bash", "/bin/sh", "/usr/bin/env"}


def _argv(command: str) -> list[str]:
    """`shlex.split`, with `./x` folded to `x`.

    The Makefile writes `bash ./scripts/…` in other recipes, and `./x` and `x`
    name the same file to every shell that runs any of these three legs.
    Without the fold, adopting the neighbouring recipes' spelling would red a
    change that altered nothing.
    """
    try:
        return [t[2:] if t.startswith("./") else t for t in shlex.split(command)]
    except ValueError:
        return []


def _invokes_script(command: str) -> bool:
    """True when this command RUNS the script — used to FIND it, not to bless it.

    ⛔ Not `_SCRIPT_REL in command`. `echo bash …/e2e_spec_lint.sh` contains
    the path and runs nothing; so does a comment. The argv is what decides.

    ⛔ Deliberately permissive about what FOLLOWS the path, because its job is
    to locate the invocation even when that invocation has been disarmed. A
    finder that rejected `… || true` would make the disarmed step invisible and
    report "no step runs the script", which is red for the wrong reason and
    sends the reader looking for a deleted step. `_is_sole_invocation` is the
    one that judges.
    """
    argv = _argv(command)
    if not argv or _SCRIPT_REL not in argv:
        return False
    head = argv[: argv.index(_SCRIPT_REL)]
    # Either the script is the command itself, or it is the argument of a
    # shell. Anything else in front of it (echo, :, true, a `-c` payload, or
    # make's `-` "ignore errors" prefix) means the path is being printed or
    # its result discarded rather than executed for its verdict.
    return all(token in _INTERPRETERS for token in head)


def _is_sole_invocation(command: str) -> bool:
    """True when the command is that invocation and NOTHING else.

    ⛔ This rejects rather than classifies, and that is the design. The three
    legs do not share failure semantics — pre-commit `shlex`-splits `entry:`
    and execs it with NO shell (so `|| true` there is a literal argument, not
    an operator), the Makefile recipe runs under `/bin/sh` with no `pipefail`,
    and a GitHub `run:` without an explicit `shell:` gets `set -e` but ALSO no
    `pipefail`. Measured under that last one against scripts exiting 1 and 3:
    `bash fail.sh | tee o.txt` and `bash fail.sh & wait` both exit 0, while
    `bash fail.sh 2>&1` and `bash fail.sh; exit 0` both propagate the script's
    OWN status (1 and 3 respectively — not a fixed 1, which an earlier version
    of this sentence claimed). So a predicate that sorted trailing tokens
    into "harmless" and "silencing" would need a different answer per leg, and
    would still be one spelling short — the same enumeration that has been
    reopened once per review round.

    What IS uniform is the correct form: this script takes no arguments and its
    exit status is the entire verdict, so the only right way to call it is to
    call it and nothing else. Anything past the path is therefore refused
    without being understood, and the reader is asked to look.

    ⛔ The cost is real and deliberate: a legitimate edit (a `timeout` wrapper,
    a redirect, a trailing comment, a multi-line `run:` block) reds this until
    someone updates it. That is the review trigger, not a bug — but it is also
    why this is the ONLY assertion written this way, and why the tests below
    pin the forms that must keep passing.
    """
    argv = _argv(command)
    return bool(argv) and argv[-1] == _SCRIPT_REL and _invokes_script(command)


@lru_cache(maxsize=1)
def _workflow_path() -> Path:
    """The workflow that RUNS the script — discovered, not named.

    ⛔ `_WORKFLOW` used to be a constant pointing at playwright.yml, which made
    every assertion here about a filename rather than about the leg. Measured:
    moving the job into `ci.yml` — which `playwright.yml`'s OWN comment
    recommends as the shape for a blocking leg, and which is strictly an
    upgrade — turned this file red with "no step in playwright.yml actually
    runs …", describing a disarming that had not happened and naming the file
    the reader had just deliberately moved the job out of. The cheapest way to
    green was to undo the upgrade.

    Exactly one workflow may run it, because two would be two answers about
    which triggers matter.
    """
    hits = [
        path
        for path in sorted((_REPO_ROOT / ".github/workflows").glob("*.y*ml"))
        for job in (yaml.safe_load(path.read_text(encoding="utf-8")) or {})
        .get("jobs", {}).values()
        for step in (job.get("steps") or [])
        if _invokes_script(str(step.get("run", "")))
    ]
    unique = sorted(set(hits))
    assert len(unique) == 1, (
        f"expected exactly one workflow to run {_SCRIPT_REL}, found "
        f"{[p.name for p in unique]}. Zero means A-13 has no server-side "
        "execution point again, which is the whole subject of #1428; two "
        "means the assertions below cannot say which one's triggers decide "
        "whether the rule runs."
    )
    return unique[0]


@lru_cache(maxsize=1)
def _workflow() -> dict:
    """Parsed once: eight call sites asked for it, and `_workflow_path` itself
    parses every workflow under `.github/workflows` to find the one that runs
    the script — the profile showed 420 `yaml.safe_load` calls for one test."""
    return yaml.safe_load(_workflow_path().read_text(encoding="utf-8"))


_TRIGGER_KEYS = frozenset({"paths", "branches", "branches-ignore"})


def _reads_trigger_key(node: ast.AST) -> bool:
    """A READ of a trigger key out of a mapping — not a write, not a mention.

    ⛔ An earlier version flagged every `ast.Constant` equal to "paths", which
    reds on the fixtures that BUILD `{"paths": …}` and on its own comparison —
    three false positives on an untouched file. Only two forms read a key.
    """
    if isinstance(node, ast.Subscript):
        return (isinstance(node.slice, ast.Constant)
                and node.slice.value in _TRIGGER_KEYS)
    # `.pop` alongside `.get`: a blind review swapped one for the other and
    # walked straight through the door with the negation rejection skipped.
    return (isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"get", "pop", "setdefault"}
            and bool(node.args)
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value in _TRIGGER_KEYS)


def _bound_names(node: ast.AST) -> list[str]:
    """Every name this one node BINDS, in any scope (#1446).

    ⛔ Exists because the door test used to exempt accessors by NAME, and a
    name is not an identity: a blind review defined a two-line `_trigger_paths`
    inside a caller, read `paths` through it with no negation rejection, and the
    file stayed green. Closing that means proving each accessor name is bound
    exactly once in the file — which needs every form of binding, not the
    `def` form alone: a parameter, a `lambda` assigned at module level, an
    import alias or a `for` target shadows a function just as well.
    """
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
        # Assign / AugAssign / AnnAssign / For / With-as / walrus /
        # comprehension targets all bind through a Name in Store context.
        return [node.id]
    if isinstance(node, ast.arg):
        return [node.arg]
    if isinstance(node, ast.alias):
        return [node.asname or node.name.split(".")[0]]
    if isinstance(node, (ast.Global, ast.Nonlocal)):
        return list(node.names)
    if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
        return [node.name] if node.name else []
    if isinstance(node, ast.MatchMapping):
        return [node.rest] if node.rest else []
    # PEP 695 type parameters (3.12+); absent on older interpreters.
    name = getattr(node, "name", None)
    if type(node).__name__ in {"TypeVar", "ParamSpec", "TypeVarTuple"} and name:
        return [name]
    return []


_CI_WORKFLOW =_REPO_ROOT / ".github/workflows/ci.yml"


def _branches_that_carry_required_checks(event: str) -> list[str]:
    """`ci.yml`'s `branches:` for this event — the repo's own declaration.

    ⛔ Not git, and not a literal. The first version asked git for
    `refs/remotes/origin/HEAD`, which is a property of how the checkout was
    MADE rather than of the repo: `git clone` writes that ref and
    `actions/checkout` does not (it does `git init` + `remote add` + `fetch`).
    Measured — in a checkout built that way, `git symbolic-ref
    refs/remotes/origin/HEAD` exits 128 with "is not a symbolic ref", and this
    file went to 1 failed on an untouched tree. `ci.yml` carries the required
    checks and states the branches it runs on, so asking IT keeps the two legs
    moving together and needs neither a network nor a particular clone shape.

    A literal `"main"` here would have been the same shape as the thing being
    checked: a name somebody typed, agreeing with itself after the repo moved.
    """
    ci = load_workflow(_CI_WORKFLOW)
    triggers = ci.get("on") or ci.get(True) or {}
    return (triggers.get(event) or {}).get("branches") or []


def _event_block(event: str) -> dict:
    triggers = _workflow().get("on") or _workflow().get(True)
    return (triggers or {}).get(event) or {}


def _trigger_paths(event: str) -> list[str]:
    """The `on.<event>.paths` list, refusing shapes this file cannot grade.

    ⛔ One of the only two places this file reads a trigger key, and that is
    the point. The first version called `reject_unmodelled_patterns` as its own
    line inside the caller; deleting that one line left the whole file green,
    because the control beside it was pinning the imported function
    rather than the wiring — the same "the control guards the helper, not the
    call" shape this repo has now recorded three times. Routing every read
    through here means the rejection cannot be dropped without dropping the
    accessor, and then there is nothing left to read patterns from.
    """
    patterns = _event_block(event).get("paths") or []
    reject_unmodelled_patterns(
        patterns, f"{_workflow_path().name}::on.{event}.paths")
    return patterns


def _trigger_branches(event: str) -> list[str]:
    """The `on.<event>.branches` list — the ninth off-switch, found by review.

    ⛔ `paths:` was covered and `branches:` two lines above it was not, in the
    same YAML block. Measured: rewriting `branches: [main]` to a name no branch
    has (2 places) left both this file and the shared path-filter module
    green, with the leg dead for every pull request into main —
    which is the only side anybody looks at before a merge. An enumeration of
    off-switches will always be one short; what stops that here is that the
    caller asserts the repo's real default branch is still listed, derived from
    git rather than typed in.
    """
    block = _event_block(event)
    ignored = block.get("branches-ignore")
    assert not ignored, (
        f"`on.{event}.branches-ignore` is {ignored!r}. GitHub makes the two "
        "keys mutually exclusive, so switching to the ignore form empties "
        "`branches:` and lands in the branch this function deliberately "
        "tolerates — measured, a blind review made that two-character edit and "
        "the leg stopped running for every push and every pull request into "
        "main with this file green. This file models the allow form only; if "
        "the ignore form is genuinely wanted, teach the comparison below what "
        "it means rather than letting it read as 'no restriction'."
    )
    return block.get("branches") or []


def _script_step() -> tuple[str, dict, dict]:
    """``(job_id, job, step)`` for the workflow step that runs the script."""
    for job_id, job in _workflow()["jobs"].items():
        for step in job.get("steps") or []:
            if _invokes_script(str(step.get("run", ""))):
                return job_id, job, step
    raise AssertionError(
        f"no step in {_workflow_path().name} actually runs {_SCRIPT_REL} — a step "
        "only mentions the path (echo, a comment, a disabled shell) is not an "
        "execution point, and this job is the only one A-13 has that does not "
        "depend on a developer's work tree being installed."
    )


# The behavioural half of A-13 (#1446). It lives in its own module because it
# needs tests/e2e/node_modules, which only the lint-specs job is guaranteed to
# have; the assertions that it RUNS there live here, because this file is
# collected by Python Tests on every pull request and that one is not.
_BEHAVIOUR_TEST_REL = "tests/lint/test_e2e_spec_lint_behaviour.py"
_BEHAVIOUR_TEST = _REPO_ROOT / "tests/lint/test_e2e_spec_lint_behaviour.py"


def _behaviour_require_env() -> str:
    """The behaviour module's `REQUIRE_ENV`, read off its AST — not retyped.

    A literal here would be a second copy of the name, and renaming it on one
    side only would leave the workflow exporting a variable nobody reads: the
    module skips, the step is green, and this file still agrees with itself.
    """
    for node in parse_py(_BEHAVIOUR_TEST).body:
        if (isinstance(node, ast.Assign)
                and [getattr(t, "id", None) for t in node.targets] == ["REQUIRE_ENV"]
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            return node.value.value
    raise AssertionError(
        f"{_BEHAVIOUR_TEST_REL} has no module-level `REQUIRE_ENV = \"…\"`. "
        "That variable is what turns its skip into a failure in CI; without a "
        "name to check, the step below cannot be shown to set it."
    )


_PYTEST_HEADS = (["python", "-m", "pytest"], ["python3", "-m", "pytest"], ["pytest"])
_PIP_HEADS = (["pip", "install"], ["python", "-m", "pip", "install"],
              ["python3", "-m", "pip", "install"])
# Output-shaping flags only. ⛔ An allow-list, refused rather than classified,
# for `_is_sole_invocation`'s reason: `-k nothing`, `--deselect`,
# `--collect-only` and `-p no:…` each turn this step green without running
# the cases, and sorting flags into harmless and silencing is the enumeration
# this file has already lost.
_PYTEST_FLAG = re.compile(r"-q|-v|-r[a-zA-Z]+|--tb=[a-z]+")
_SHELL_META = set(";|&<>`$()")


def _runs_behaviour_test(run: str) -> bool:
    """True when this `run:` block executes the behavioural module and its exit
    status is the step's.

    The grammar is deliberately tiny: any number of `pip install …` lines, then
    the pytest line LAST. Last, because a step's status is its last command's
    whatever `set -e` does; and nothing else, because `set +e`, `|| true` or a
    trailing `exit 0` would each make a red module a green step.
    """
    lines = [ln.strip() for ln in run.splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return False
    *setup, last = lines
    argv = _argv(last)
    head = next((h for h in _PYTEST_HEADS if argv[:len(h)] == h), None)
    if head is None:
        return False
    rest = argv[len(head):]
    if rest.count(_BEHAVIOUR_TEST_REL) != 1 or not all(
            t == _BEHAVIOUR_TEST_REL or _PYTEST_FLAG.fullmatch(t) for t in rest):
        return False
    for line in setup:
        tokens = _argv(line)
        if not any(tokens[:len(h)] == h for h in _PIP_HEADS):
            return False
        if any(set(t) & _SHELL_META for t in tokens):
            return False
    return True


# --------------------------------------------------------------------------
# Negative controls for the readers above. The real files are all in the state
# these tests want, so asserting only against them cannot tell a working reader
# from a constant — a blind review replaced `_hook` and `_make_recipe` with
# hard-coded returns and this file stayed green.
# --------------------------------------------------------------------------

_FAKE_MAKEFILE = (
    "other-target: ## something else\n"
    "\t@echo other\n"
    "\n"
    "lint-e2e: ## A-13\n"
    "\t@# 說明：本來是 scripts/tools/lint/e2e_spec_lint.sh\n"
    "\t@cd tests/e2e && npm run --silent lint\n"
    "\n"
    "next-target:\n"
    "\t@bash scripts/tools/lint/e2e_spec_lint.sh\n"
)


def test_make_commands_ignores_comments_and_stops_at_the_next_target() -> None:
    """⛔ Both halves were measured to matter.

    Keeping comment lines let a comment naming the script satisfy the caller
    assertion. Not stopping at the next target let ANY target in the Makefile
    satisfy it — including, in the fixture below, one that really does invoke
    the script while `lint-e2e` itself no longer does.
    """
    commands = _make_commands(_FAKE_MAKEFILE, "lint-e2e")
    assert commands == ["cd tests/e2e && npm run --silent lint"], commands
    assert not any(_invokes_script(c) for c in commands), (
        "a comment mentioning the script was read as a command"
    )
    assert _make_commands(_FAKE_MAKEFILE, "next-target") == [
        "bash scripts/tools/lint/e2e_spec_lint.sh"
    ]


_ACCEPTED_SPELLINGS = (
    f"bash {_SCRIPT_REL}",
    f"sh {_SCRIPT_REL}",
    f"/bin/bash {_SCRIPT_REL}",
    f"/bin/sh {_SCRIPT_REL}",
    f"/usr/bin/env bash {_SCRIPT_REL}",
    _SCRIPT_REL,
    # The Makefile writes `bash ./scripts/…` in neighbouring recipes; adopting
    # that spelling here changes nothing and must not red.
    f"bash ./{_SCRIPT_REL}",
    f"./{_SCRIPT_REL}",
)


def test_invokes_script_separates_running_from_mentioning() -> None:
    """The six disarms a blind review walked through, as a fixture."""
    assert _invokes_script(f"bash {_SCRIPT_REL}")
    assert _invokes_script(f"sh {_SCRIPT_REL}")
    assert _invokes_script(_SCRIPT_REL)

    for disarmed in (
        f"echo bash {_SCRIPT_REL}",
        f"echo {_SCRIPT_REL}",
        f'bash -c ":" {_SCRIPT_REL}',
        f"true {_SCRIPT_REL}",
        f"# {_SCRIPT_REL}",
        "cd tests/e2e && npm run --silent lint",
    ):
        assert not _invokes_script(disarmed), (
            f"{disarmed!r} was read as running the script. Every one of these "
            "keeps the path visible while executing nothing, which is exactly "
            "how a caller assertion based on substring containment was walked "
            "through six ways."
        )


def test_make_commands_keeps_the_ignore_errors_prefix_attached() -> None:
    """⛔ The half a blind review walked straight through.

    `_make_commands` used to `.lstrip("-")` alongside `@` and `+`, so a recipe
    line of `-bash <script>` reduced to the same string as the honest call and
    read as a valid invocation. Measured in a container against a script that
    exits 1: `@bash fail.sh` gives `make` rc=2, `-bash fail.sh` gives rc=0 —
    the lint runs and its verdict is discarded.

    Paired, because stripping too little is its own failure: `@` and `+` change
    nothing about the exit status and must still be dropped, or the honest
    recipe line reds.
    """
    tolerated = (
        f"lint-e2e:\n\t@bash {_SCRIPT_REL}\n",
        f"lint-e2e:\n\t+bash {_SCRIPT_REL}\n",
        f"lint-e2e:\n\t@+bash {_SCRIPT_REL}\n",
        f"lint-e2e:\n\tbash {_SCRIPT_REL}\n",
    )
    for makefile in tolerated:
        commands = _make_commands(makefile, "lint-e2e")
        assert any(_is_sole_invocation(c) for c in commands), (
            f"{makefile!r} reduced to {commands!r}, which no longer reads as "
            "an invocation. These prefixes do not touch the exit status."
        )

    for makefile in (
        f"lint-e2e:\n\t-bash {_SCRIPT_REL}\n",
        f"lint-e2e:\n\t@-bash {_SCRIPT_REL}\n",
        f"lint-e2e:\n\t-@bash {_SCRIPT_REL}\n",
    ):
        commands = _make_commands(makefile, "lint-e2e")
        assert not any(_is_sole_invocation(c) for c in commands), (
            f"{makefile!r} reduced to {commands!r} and read as a valid "
            "invocation, but make discards this line's exit status."
        )


def test_is_sole_invocation_refuses_trailing_tokens_but_not_spellings() -> None:
    """⛔ The over-tightness control, which the first version of this file lacked.

    `_is_sole_invocation` refuses anything after the path without interpreting
    it, so the only thing standing between it and an assertion nobody can
    satisfy is this list of forms that MUST keep passing. Both halves were
    measured: the rejected forms exit 0 under a GitHub `run:` step's real shell
    (`set -e`, no `pipefail`) against a script that exits 1, and the tolerated
    forms are the spellings the repo's own recipes already use.
    """
    missing = sorted(
        i for i in _INTERPRETERS
        if not any(a.startswith(i + " ") for a in _ACCEPTED_SPELLINGS))
    assert not missing, (
        f"{missing} were added to `_INTERPRETERS` without a case below. That "
        "set is the last enumeration left in this file, and it grew by one "
        "(`/bin/sh`) in a commit where nothing could see the change — every "
        "member has to appear here or the set is unobserved."
    )

    for accepted in _ACCEPTED_SPELLINGS:
        assert _is_sole_invocation(accepted), (
            f"{accepted!r} was refused. This spelling runs the script and lets "
            "its exit status stand, so refusing it is a false red — and a "
            "false red here is paid by whoever next touches an unrelated line."
        )

    for refused in (
        f"bash {_SCRIPT_REL} || true",
        f"bash {_SCRIPT_REL} || exit 0",
        f"bash {_SCRIPT_REL} | tee out.txt",
        f"bash {_SCRIPT_REL} &",
        f"bash {_SCRIPT_REL} 2>&1",
        f"bash {_SCRIPT_REL}  # A-13",
        f"timeout 300 bash {_SCRIPT_REL}",
        f"echo bash {_SCRIPT_REL}",
        f'bash -c ":" {_SCRIPT_REL}',
    ):
        assert not _is_sole_invocation(refused), (
            f"{refused!r} was accepted. Whether this particular form silences "
            "the result is exactly the question this predicate declines to "
            "answer: the last four rounds of review each found one more "
            "spelling, so anything past the path is refused and looked at."
        )


def test_runs_behaviour_test_accepts_the_plain_forms_and_refuses_disarms() -> None:
    """Control for `_runs_behaviour_test`: on the real workflow it only ever
    sees the one form that should pass, so a `return True` body would be
    invisible without this table. Both halves, for the reason the sibling
    control for `_is_sole_invocation` gives."""
    f = _BEHAVIOUR_TEST_REL
    pip = "pip install pytest pyyaml -c requirements/ci-constraints.txt"
    for accepted in (
        f"{pip}\npython -m pytest {f} -q -rs\n",
        f"python3 -m pytest {f}",
        f"pytest {f} -q",
        f"# install first\n{pip}\npython -m pytest {f} --tb=short -rsx\n",
    ):
        assert _runs_behaviour_test(accepted), (
            f"{accepted!r} runs the module and lets its status stand, but was "
            "refused — a false red paid by whoever next touches this step.")

    for refused in (
        f"{pip}\npython -m pytest {f} -q || true\n",
        f"{pip}\npython -m pytest {f} -k nothing\n",
        f"{pip}\npython -m pytest {f} --collect-only\n",
        f"{pip}\npython -m pytest {f} --deselect {f}\n",
        f"{pip}\npython -m pytest {f}\nexit 0\n",
        f"set +e\n{pip}\npython -m pytest {f}\n",
        f"{pip} || true\npython -m pytest {f}\n",
        f"echo python -m pytest {f}",
        f"{pip}\npython -m pytest tests/lint/test_e2e_spec_lint.py\n",
        "",
    ):
        assert not _runs_behaviour_test(refused), (
            f"{refused!r} was read as running the behavioural module with its "
            "verdict intact. Each of these either runs no case or makes a red "
            "module a green step.")


def test_reading_a_paths_list_goes_through_the_negation_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⛔ Exercises the ACCESSOR, so the wiring is what is under test.

    An import that is never reached is the same as no import, and asserting on
    the imported function alone does not notice when the call site goes away —
    measured: deleting the call from the caller left this file green
    while a test named for the wiring stayed green. Feeding a negated list
    through `_trigger_paths` means removing either the rejection or the
    accessor reds this.

    The tolerated case carries the same weight: a `paths:` list of ordinary
    patterns must come back untouched, or every workflow edit reds.
    """
    def _fake(paths: list[str]) -> dict:
        return {"on": {"push": {"paths": paths}}}

    monkeypatch.setattr(
        __name__ + "._workflow", lambda: _fake(["tests/e2e/**", "package.json"]))
    assert _trigger_paths("push") == ["tests/e2e/**", "package.json"]

    monkeypatch.setattr(
        __name__ + "._workflow", lambda: _fake(["tests/e2e/**", "!tests/e2e/**"]))
    with pytest.raises(AssertionError, match="exclusion patterns"):
        _trigger_paths("push")


def test_bound_names_sees_every_way_to_bind_a_name() -> None:
    """Control for `_bound_names`: on this file every accessor is bound once,
    so a body of `return []` — or one that only knew `def` — would leave the
    door test green. Every form below rebinds `x`, and each must be seen."""
    def _count(src: str) -> int:
        return sum(n == "x" for node in ast.walk(ast.parse(src))
                   for n in _bound_names(node))

    for src in (
        "def x(): pass",
        "async def x(): pass",
        "class x: pass",
        "x = 1",
        "x += 1",
        "x: int = 1",
        "for x in []: pass",
        "with open('f') as x: pass",
        "(x := 1)",
        "def f(x): pass",
        "def f(*, x): pass",
        "def f(*x): pass",
        "def f(**x): pass",
        "f = lambda x: x",
        "import x",
        "import x.y",
        "import os as x",
        "from os import x",
        "from os import path as x",
        "def f():\n    global x",
        "def f():\n    def g():\n        nonlocal x",
        "[0 for x in []]",
        "try:\n    pass\nexcept Exception as x:\n    pass",
        "del x",
    ):
        assert _count(src) == 1, (
            f"{src!r} binds `x` and `_bound_names` counted {_count(src)}. The "
            "door test's 'bound exactly once' is only as wide as this.")

    for src in ("x()", "print(x)", "y = x", "s = 'x'", "obj.x = 1", "d['x'] = 1"):
        assert _count(src) == 0, (
            f"{src!r} does not bind `x` but was counted — a false rebinding "
            "makes the door test unsatisfiable on an honest file.")


def test_nothing_in_this_file_reads_a_trigger_key_around_the_accessor() -> None:
    """⛔ The accessor only helps while it is the only door.

    The test above proves `_trigger_paths` rejects a negation. It cannot notice
    a caller that stops calling it: measured, inlining the old two-line read
    back into the trigger test left this file green with the rejection
    bypassed. So the last step is mechanical, and it reads THIS file's own AST.

    ⛔ The quantifier is the MODULE, not a list of function bodies. The first
    version iterated `ast.FunctionDef` and skipped `_trigger_paths`, which put
    every module-level statement outside it: a blind review hoisted the read to
    module scope in one edit and this file stayed green with the
    rejection bypassed. `ast.FunctionDef` is an enumeration wearing a
    quantifier's clothes — it misses module scope, `async def`, lambdas and
    comprehensions alike. Walking the whole tree and subtracting the accessor's
    own nodes cannot miss a scope, because it never names one.

    ⛔ And the exemption is an IDENTITY, not a name (#1446). It used to cover
    every `def` called `_trigger_paths` anywhere in the tree, so a blind review
    defined a second one inside a caller — two lines, reading `paths` with no
    negation rejection — and this file stayed green. Now each accessor must be
    a `def` directly in the module body, and its name must be bound exactly
    once in the whole file (`_bound_names` lists what counts as binding), so
    the node exempted below is the only thing that name can refer to.
    """
    tree = parse_py(__file__)
    accessor_names = {"_trigger_paths", "_trigger_branches",
                      "_branches_that_carry_required_checks"}
    accessors = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name in accessor_names
    ]
    assert sorted(a.name for a in accessors) == sorted(accessor_names), (
        f"the accessors {sorted(accessor_names)} are not each defined exactly "
        f"once at module level (found {sorted(a.name for a in accessors)}). "
        "They are the only places allowed to read a trigger key, so a missing "
        "one makes this check permit every read in the file — restore it, or "
        "delete this test in the same commit so the loss is visible. A nested "
        "or conditional definition does not count: only a top-level `def` is "
        "unambiguously the thing a call by that name reaches."
    )
    bindings: dict[str, list[int]] = {name: [] for name in accessor_names}
    for node in ast.walk(tree):
        for name in _bound_names(node):
            if name in bindings:
                bindings[name].append(getattr(node, "lineno", 0))
    rebound = {name: lines for name, lines in bindings.items() if len(lines) != 1}
    assert not rebound, (
        f"{rebound} — an accessor name is bound more than once in this file "
        "(a nested `def`, a parameter, an assignment, an import alias …). The "
        "exemption below is granted to the module-level `def` only, so any "
        "second binding of the same name is either shadowing it — a caller "
        "reading trigger keys through a look-alike that skips the negation "
        "rejection — or replacing it after the fact. Rename whichever one is "
        "not the accessor."
    )
    inside_accessors = {
        id(node) for a in accessors for node in ast.walk(a)
    }

    offenders = sorted(
        f"line {node.lineno}"
        for node in ast.walk(tree)
        if _reads_trigger_key(node) and id(node) not in inside_accessors
    )
    assert not offenders, (
        f"{offenders} read one of {sorted(_TRIGGER_KEYS)} outside "
        f"{sorted(accessor_names)}. Every read goes through an accessor, "
        "because that is the only thing that makes the negation rejection "
        "unskippable — a second reader is a second answer, and the one it "
        "gives is 'covered' for a pattern that removes coverage. Extend the "
        "accessor instead of reading around it."
    )


def test_silencing_keys_names_every_measured_way_off_the_commit_path() -> None:
    """⛔ Control for the loosened `stages:` rule, which is otherwise dead code.

    The real hook has no `stages:` key, so `stages is None` short-circuits and
    the half that does the judging never runs: measured, replacing the literal
    `"pre-commit"` in the old inline predicate with a nonsense stage left this
    file green. Loosening a rule and pairing it with controls are the
    same decision — the sibling loosening in `_is_sole_invocation` got its
    tolerated/refused table in the same commit and this one did not.
    """
    live = {"id": "playwright-lint"}
    for hook, config, why in (
        ({**live, "stages": ["manual"]}, {}, "hook stages omit pre-commit"),
        ({**live, "stages": []}, {}, "hook stages empty"),
        (live, {"default_stages": ["manual"]}, "top-level default_stages"),
        (live, {"default_stages": ["pre-push"]}, "top-level, pre-push only"),
        ({**live, "types": ["python"]}, {}, "types narrowed"),
        ({**live, "exclude_types": ["ts"]}, {}, "exclude_types subtracts"),
        ({**live, "types_or": ["python"]}, {}, "types_or narrows"),
        ({**live, "exclude": ".*"}, {}, "hook exclude"),
        (live, {"exclude": ".*"}, "top-level exclude"),
        (live, {"files": "^nomatch$"}, "top-level files"),
    ):
        assert _silencing_keys(hook, config), (
            f"{why}: {hook!r} + {config!r} was read as still running on "
            "commit. Every one of these was measured to skip the hook while "
            "leaving `files:` intact."
        )

    for hook, config, why in (
        (live, {}, "no stages anywhere — pre-commit's own default"),
        (live, {"default_stages": ["pre-commit"]}, "this repo's actual config"),
        ({**live, "stages": ["pre-commit", "pre-push"]}, {},
         "widening, measured to keep running"),
        ({**live, "stages": ["pre-commit"]}, {"default_stages": ["manual"]},
         "hook overrides a narrowed default"),
        ({**live, "types": ["file"]}, {}, "types spelled as the default"),
        ({**live, "exclude_types": []}, {}, "empty exclude_types"),
    ):
        assert not _silencing_keys(hook, config), (
            f"{why}: {hook!r} + {config!r} was read as silenced. A rule that "
            "reds on legitimate config gets loosened by whoever hits it next, "
            "and the loosening will not come with controls."
        )


def test_the_trigger_key_reader_tells_reads_from_writes_and_mentions() -> None:
    """⛔ Control for `_reads_trigger_key`, which otherwise never returns True.

    On a clean tree the door test's offender list is empty either way, so the
    predicate is unobserved: measured, `return False` as its whole body left
    this file green. That is the same "only ever fed inputs that should
    pass" shape this file already pins for `_is_sole_invocation` — the
    discipline has to reach the helper written last, too.

    Both directions matter. Too narrow and the door opens; too broad and it
    reds on the fixtures that BUILD a trigger dict, which is exactly what the
    first version did (three false positives on an untouched file).
    """
    def _nodes(src: str) -> list[ast.AST]:
        return list(ast.walk(ast.parse(src)))

    for src in (
        'x["paths"]',
        'x.get("paths")',
        'cfg["on"]["push"]["branches"]',
        'cfg.get("branches", [])',
        '[p for p in wf["paths"]]',
        'f = lambda w: w["branches"]',
    ):
        assert any(_reads_trigger_key(n) for n in _nodes(src)), (
            f"{src!r} reads a trigger key and was not detected. The door test "
            "is only as wide as this predicate."
        )

    for src in (
        '{"paths": paths}',                      # builds one
        '{"on": {"push": {"branches": br}}}',    # builds one
        'x["pathsep"]',                          # different key
        'x.get("paths_extra")',                  # different key
        'os.environ.get(name)',                  # non-constant key
        's = "paths"',                           # mentions it
        'assert node.args[0].value == "paths"',  # compares it
    ):
        assert not any(_reads_trigger_key(n) for n in _nodes(src)), (
            f"{src!r} does not read a trigger key but was flagged. A predicate "
            "that bites the fixtures makes the door test unsatisfiable, and "
            "the cheapest way out of that is deleting the door."
        )


# --------------------------------------------------------------------------
# The contract.
# --------------------------------------------------------------------------


def test_all_three_entry_points_run_the_one_script() -> None:
    """⛔ The "single source of truth" claim must be checkable, not prose.

    The script's header names three entry points. Before #1428 the same claim
    was made in `frontend-quality-backlog.md` about a Makefile target that
    nothing invoked — wrong, and it stayed wrong because no test read it.
    """
    assert _SCRIPT.is_file(), f"{_SCRIPT_REL} is missing"

    hook = _hook()
    entry = str(hook.get("entry", ""))
    assert _is_sole_invocation(entry), (
        f"the `playwright-lint` hook's entry is {entry!r}, which is not just a "
        f"call to {_SCRIPT_REL}. ⛔ Inlining the command here is what the "
        "script exists to stop: the hook, `make lint-e2e` and the CI job then "
        "drift independently, which is how the CI leg came to be missing."
    )
    silenced = _silencing_keys(hook, _precommit_config())
    assert not silenced, (
        f"the `playwright-lint` hook is off the commit path: {silenced}. "
        "⛔ These are checked by VALUE, not by key existence: adding `pre-push` "
        "alongside `pre-commit` is a legitimate widening and was measured to "
        "keep the hook running, so it must not red here. Each entry above was "
        "measured against real pre-commit in a throwaway repo — `stages: "
        "[manual]` and a top-level `default_stages: [manual]` both print "
        "\"No hook with id 'playwright-lint' in stage 'pre-commit'\" and exit "
        "0, while `types: [python]` and `exclude_types: [ts]` both print "
        "\"(no files to check) Skipped\" with `files:` still reading correctly."
    )
    assert "exclude" not in hook, (
        "the hook grew an `exclude:` pattern, which can empty its file set "
        "without touching `files:` — measured: `exclude: .*` reports "
        "'(no files to check) Skipped' while `files:` still reads correctly. "
        "If some path genuinely must be exempt, say so in `files:` where the "
        "whole selection is readable at once."
    )

    commands = _make_commands(_lib_makefile.text(_REPO_ROOT), "lint-e2e")
    assert any(_is_sole_invocation(c) for c in commands), (
        f"`make lint-e2e` runs {commands!r}, none of which is a bare call to "
        f"{_SCRIPT_REL}. ⛔ Note a leading `-` counts as failure here: make's "
        "`-` prefix discards the line's exit status, so `-bash <script>` runs "
        "the lint and throws the answer away (measured: `make` rc=0 against a "
        "script that exited 1)."
    )

    _script_step()  # raises with its own message when no step runs the script


def test_the_ci_legs_signal_is_not_silently_switched_off() -> None:
    """⛔ What this can prove, and what it deliberately does NOT claim.

    It does NOT prove A-13 is enforced. Enforcement lives in branch protection,
    and this job is not among main's required contexts (checked against the
    API on 2026-08-14), so this leg can report red and a merge still happens.
    (`Smoke Tests (Chromium)`, which runs the parked-tests reporter, IS
    required since #1428 — reported by ci.yml's `smoke-tests` gate.) No in-repo test can read that setting. This
    test's earlier name — "cannot be switched off without this test noticing" —
    promised exactly that, and a blind review produced the counterexample: one
    `- '!tests/e2e/**'` line in `paths:` switched the leg off with this file at
    green, and so was `tests/ops/test_ci_path_filter_coverage.py`.

    What it proves is narrower and still worth having: the signal is not
    silenced without a red line appearing in a diff someone reads. The ways to
    silence it do not share a carrier, so each is checked where it lives —
    `if:`, `continue-on-error:` and `needs:` here, the invocation itself via
    `_is_sole_invocation`, and the `paths:` filter in the trigger test below.

    Measured on this very workflow: `if: false` on the job and
    `continue-on-error: true` on the step each left this whole file passing,
    with the only server-side execution point A-13 has turned off and nothing
    in the repo red. `tests/ops/test_ci_path_filter_coverage.py` does not cover
    this — it asks which scripts a workflow's `paths:` must list, not whether
    the job runs.
    """
    job_id, job, step = _script_step()

    run = str(step.get("run", ""))
    assert _is_sole_invocation(run), (
        f"the step's `run:` is {run!r}, which is not just a call to "
        f"{_SCRIPT_REL}. ⛔ Refused without being interpreted — see "
        "`_is_sole_invocation` for why trailing tokens are not sorted into "
        "harmless and silencing. Measured under this step's actual shell (it "
        "sets no `shell:`, so `set -e` applies and `pipefail` does NOT): "
        "appending `|| true`, `|| exit 0`, `| tee out.txt` or `& wait` each "
        "makes the step exit 0 while the lint fails. If a wrapper is genuinely "
        "needed here, add it AND update this assertion, so it is a change "
        "somebody agreed to rather than one nobody saw."
    )

    assert "if" not in job, (
        f"job {job_id!r} grew an `if:` condition ({job.get('if')!r}). This job "
        "is the only place A-13 runs that does not depend on a developer's "
        "work tree; a condition on it is indistinguishable from deleting it, "
        "and the check reports nothing rather than reporting red."
    )
    assert "if" not in step, (
        f"the step running {_SCRIPT_REL} grew an `if:` ({step.get('if')!r}). "
        "A skipped step is a green job."
    )
    for where, node in (("job", job), ("step", step)):
        assert node.get("continue-on-error") in (None, False), (
            f"{where} sets `continue-on-error: {node.get('continue-on-error')!r}`. "
            "⛔ This is the cheapest way to make a red A-13 go away, and the "
            "workflow's own comments describe the leg as advisory — which is "
            "about branch protection, not about swallowing the result. An "
            "advisory check that cannot report red is decoration."
        )
    assert not job.get("needs"), (
        f"job {job_id!r} grew `needs: {job.get('needs')!r}`. GitHub skips a job "
        "whose dependency was skipped or failed, so a `needs:` here hands the "
        "off-switch to another job."
    )


def test_the_behavioural_step_builds_no_go_binary() -> None:
    """The behavioural step runs only eslint and a handful of Python tests;
    none needs da-guard, da-crdecode or da-read. tests/conftest.py builds all
    three up front for every session with `go` — minutes on the runner's cold
    Go cache, which ran this job out of its then 5-minute cap. The step
    declares it needs none (`VIBE_TEST_GO_BINARIES=skip`; the variable's
    contract is pinned in tests/shared/test_session_go_binaries_opt_out.py).
    """
    _, job, _ = _script_step()
    steps = job.get("steps") or []
    (step,) = [st for st in steps if _runs_behaviour_test(str(st.get("run", "")))]
    env = {**(_workflow().get("env") or {}), **(job.get("env") or {}),
           **(step.get("env") or {})}
    assert str(env.get("VIBE_TEST_GO_BINARIES")) == "skip", (
        f"`VIBE_TEST_GO_BINARIES` is {env.get('VIBE_TEST_GO_BINARIES')!r} for "
        "the behavioural step, not \"skip\": its pytest session builds three Go "
        "binaries it never runs before the first test starts.")


def test_the_behavioural_test_runs_in_the_job_that_installs_eslint() -> None:
    """⛔ The execution point for `test_e2e_spec_lint_behaviour.py` (#1446).

    That module is the only thing that proves the chain under the script still
    CATCHES a parked spec — it replaced a column of read-the-config assertions
    that five rounds of blind review walked through one spelling at a time. It
    needs `tests/e2e/node_modules`, so everywhere else it skips, and a skip is
    not a pass: this step is where it must run, with the variable that turns
    the skip into a failure, after the install that makes it runnable.

    Checked here rather than in that module because this file is collected by
    Python Tests on every pull request; the behaviour module itself only runs
    when `playwright.yml` does.

    `playwright.yml` carries no `paths:` since #3756, so a pull request
    touching only `.pre-commit-config.yaml` or the Makefile starts it too.
    Those two entry points are guarded by
    `test_all_three_entry_points_run_the_one_script`, which the behavioural
    module could not see anyway.
    """
    job_id, job, _ = _script_step()
    steps = job.get("steps") or []
    hits = [i for i, st in enumerate(steps)
            if _runs_behaviour_test(str(st.get("run", "")))]
    assert len(hits) == 1, (
        f"job {job_id!r} has {len(hits)} step(s) that run {_BEHAVIOUR_TEST_REL} "
        "as `pip install …` lines followed by a bare pytest call. Zero means "
        "nothing executes the behavioural proof — or the step was wrapped in "
        "something (`|| true`, `-k`, a trailing command) that `_runs_behaviour_"
        "test` refuses without interpreting; two means it is unclear which "
        "one this assertion is about."
    )
    index = hits[0]
    step = steps[index]

    installs = [i for i, st in enumerate(steps)
                if _argv(str(st.get("run", "")).strip())[:2] == ["npm", "ci"]]
    assert installs and installs[0] < index, (
        f"the behavioural step (#{index}) does not come after an `npm ci` "
        f"step (found at {installs}). Before the install there is no eslint "
        "to run, so the module either skips or — with its variable set — "
        "fails for a reason that says nothing about the chain."
    )

    name = _behaviour_require_env()
    env = {**(_workflow().get("env") or {}), **(job.get("env") or {}),
           **(step.get("env") or {})}
    assert str(env.get(name)) == "1", (
        f"`{name}` is {env.get(name)!r} for the behavioural step, not \"1\". "
        "Without it a missing node_modules makes every case SKIP and the step "
        "reports green having checked nothing — the skip-as-green shape this "
        "module was written to avoid."
    )

    for where, node in (("job", job), ("step", step)):
        assert "if" not in node, (
            f"the {where} running the behavioural test has an `if:` "
            f"({node.get('if')!r}). A skipped step is a green job.")
        assert node.get("continue-on-error") in (None, False), (
            f"the {where} running the behavioural test sets "
            f"`continue-on-error: {node.get('continue-on-error')!r}`, which "
            "turns its red into a green job.")
    shells = {
        "step": step.get("shell"),
        "job defaults": ((job.get("defaults") or {}).get("run") or {}).get("shell"),
        "workflow defaults": ((_workflow().get("defaults") or {}).get("run")
                              or {}).get("shell"),
    }
    assert not any(shells.values()), (
        f"a `shell:` is set for the behavioural step ({shells}). The grammar "
        "`_runs_behaviour_test` accepts is read under the runner's default "
        "bash; another shell changes what those lines mean, so it is refused "
        "until somebody teaches that function what the new one does."
    )


def test_editing_a_spec_or_the_runner_triggers_the_workflow() -> None:
    """⛔ A path-filtered workflow does not run for files outside its filter.

    Two measured holes, opposite ends of the same rule: dropping
    `tests/e2e/**` from `paths:` (the trigger for the change class A-13 exists
    to catch) left this file green, and before #1428 the runner itself
    was outside the filter, so a pull request that only edited it never started
    the one CI leg that executes it.

    Evaluated, not string-matched: `tests/e2e/**` could legitimately be spelled
    another way, and an assertion on the literal would then demand a rewrite
    for a change that broke nothing.

    ⛔ Third hole, found by blind review and the reason
    `reject_unmodelled_patterns` is imported rather than rewritten here: the
    `any()` below absorbs a negation. `_match_segments` reads `!tests/e2e/**`
    as a literal first segment `"!tests"`, answers False, and the surviving
    positive pattern still reports "covered". Measured — adding that one line
    beside the existing `tests/e2e/**` (2 places) left this file and the
    shared module both green, with the leg off. The shared module had
    already written this rule down; importing
    it into this second caller is what stops the two answers from drifting.
    """
    # rglob, not glob: `test_hook_files_pattern_selects_specs_and_its_own_inputs`
    # below requires `tests/e2e/nested/thing.spec.js` to be selected, so a
    # non-recursive search here contradicts the same file two screens down —
    # measured, moving the suite into `tests/e2e/specs/` reported "no E2E
    # specs found", which reads as a deletion rather than a move.
    specs = sorted((_REPO_ROOT / "tests" / "e2e").rglob("*.spec.ts"))
    assert specs, "no E2E specs found — the sample below would prove nothing"
    sample = specs[0].relative_to(_REPO_ROOT).as_posix()

    for event in ("push", "pull_request"):
        branches = _trigger_branches(event)
        required = _branches_that_carry_required_checks(event)
        missing = [b for b in required if b not in branches] if branches else []
        assert not missing, (
            f"`on.{event}.branches` is {branches!r}, which omits {missing} — "
            f"branches `ci.yml` runs its required checks on. This leg then "
            "never runs for the event that matters and reports nothing rather "
            "than reporting red. ⛔ An ABSENT `branches:` is fine and "
            "deliberately tolerated: it means every branch, which is a "
            "superset. Widening is always allowed; only dropping one of "
            "ci.yml's branches reds."
        )
        patterns = _trigger_paths(event)
        if not patterns:
            # ⛔ Absent `paths:` means EVERY path, so the invariant below holds
            # trivially and widening must not red. The first version asserted
            # the list was non-empty, which made "run A-13 on every PR into
            # main" — a strict increase in coverage — indistinguishable from
            # deleting the filter's coverage, while the `branches:` assertion
            # two lines up documents the opposite treatment for the same YAML
            # shape. `paths-ignore:` lands here too, correctly: it also cannot
            # exclude a spec without excluding everything this asks about.
            continue
        for target, why in (
            (sample, "editing an E2E spec is the change class A-13 guards"),
            (_SCRIPT_REL, "editing the runner is the change most likely to break it"),
            # #1446: the behavioural module only runs in this workflow, so an
            # edit to it that this filter missed would land unexecuted.
            (_BEHAVIOUR_TEST_REL,
             "the behavioural A-13 test runs only in this workflow"),
        ):
            assert any(
                _match_segments(pattern.split("/"), target.split("/"))
                for pattern in patterns
            ), (
                f"`on.{event}.paths` does not match {target!r} — {why}, and a "
                "pull request doing exactly that would not start this workflow."
            )


def test_hook_files_pattern_selects_specs_and_its_own_inputs() -> None:
    """Paired: the things that must be selected, and the things that must not.

    Only pinning the first half lets the pattern drift towards matching
    everything, which would make every commit in a fresh work tree demand an
    `npm ci`; only pinning the second half lets it drift to matching nothing.
    """
    pattern = re.compile(str(_hook()["files"]))

    for path in (
        "tests/e2e/portal-home.spec.ts",
        "tests/e2e/nested/thing.spec.js",
        "tests/e2e/eslint.config.mjs",
        "tests/e2e/package.json",
        "tests/e2e/package-lock.json",
        _SCRIPT_REL,
    ):
        assert pattern.search(path), f"{path!r} should be selected by the hook"

    for path in (
        ".pre-commit-config.yaml",
        "Makefile",
        "make/lint.mk",  # where the lint-e2e target lives (#5021 PR-6b)
        "tests/e2e/playwright.config.ts",
        "tests/e2e/fixtures/axe-helper.ts",
        "docs/scenarios/gitops-ci-integration.md",
    ):
        assert not pattern.search(path), (
            f"{path!r} should NOT be selected — every extra match is a work "
            "tree that must run `npm ci` before it can commit an unrelated "
            "change."
        )


def test_the_script_probes_for_presence_not_for_an_executable_bit() -> None:
    """⛔ A static pin, because this one cannot be discriminated behaviourally.

    `-e` and `-x` are not distinguishable on the platform this repo is
    developed on: measured, `node_modules/.bin/eslint` reports as executable
    under Git Bash, so swapping the probe to `-x` leaves every behavioural case
    green. The distinction still matters — the executable bit carries no
    reliable meaning across the filesystems this runs on, and a work tree that
    is in fact ready must not be reported as missing — so it is pinned by
    reading the script instead. Same shape as the repo's other cross-platform
    rules: where behaviour cannot separate the two, pin the source.
    """
    text = _SCRIPT.read_text(encoding="utf-8")
    # ⛔ Tolerant of shell hygiene that changes nothing: quoting the path,
    # a `./` prefix, `[[ ]]`. An earlier version pinned the bare unquoted
    # literal, so adding quotes reported "the eslint probe uses []" and then
    # lectured about `-x` — a message that names neither the edit nor the
    # rule, for a change with zero behavioural effect.
    probes = re.findall(
        r"\[\[?\s*!\s*(-[a-z])\s+[\"']?(?:\./)?node_modules/\.bin/eslint[\"']?\s*\]",
        text)
    assert probes == ["-e"], (
        f"the eslint probe uses {probes!r}. It must be `-e`: `-x` asks about a "
        "permission bit that Windows filesystems do not carry meaningfully, "
        "and answering 'missing' for a tree that is installed sends the reader "
        "to run `npm ci` again, which will not help."
    )


def _throwaway_tree(tmp_path: Path) -> Path:
    """A repo-shaped tree holding a copy of the script, and nothing else."""
    root = tmp_path / "repo"
    (root / "scripts" / "tools" / "lint").mkdir(parents=True)
    shutil.copy2(_SCRIPT, root / "scripts" / "tools" / "lint" / _SCRIPT.name)
    return root


def _run(root: Path, extra_path: Path | None = None):
    env = dict(os.environ)
    if extra_path is not None:
        env["PATH"] = f"{extra_path}{os.pathsep}{env['PATH']}"
    return subprocess.run(
        [_BASH, str(root / "scripts" / "tools" / "lint" / _SCRIPT.name)],
        # ⛔ Explicit DEVNULL, matching the other subprocess calls in this file.
        # Without it these cases inherit whatever stdin the runner has, and a
        # runner that hands them a closed handle turns all four behavioural
        # cases into `OSError: [WinError 6]` — a failure that looks like the
        # script and is not. Measured: with the inherited handle they need
        # `pytest -s` to pass; with DEVNULL they pass either way.
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )


def test_bash_is_available_wherever_this_suite_is_meant_to_run() -> None:
    """⛔ Without this, `_BASH = None` turns four cases into a silent skip.

    Measured: setting it to None leaves every behavioural case skipped and
    the file green — the
    skip-as-green shape this repo has a documented history with. The skips are
    legitimate on a developer box without bash; they are not legitimate on the
    runners, and every job in this repo's workflows is `ubuntu-latest`.
    """
    if not os.environ.get("CI"):
        pytest.skip("only meaningful where the suite is required to be complete")
    assert _BASH is not None, (
        "bash is not on PATH in CI, so the behavioural half of this file "
        "skipped rather than ran. A skipped guard reports the same green as a "
        "passing one."
    )


@pytest.mark.skipif(_BASH is None, reason="bash is required to run the script")
def test_missing_e2e_directory_is_an_error_not_a_pass(tmp_path: Path) -> None:
    """A checkout with no tests/e2e must fail loudly rather than report success.

    ⛔ The assertion names the script's own prefix, not the string "tests/e2e".
    Measured: deleting the guard entirely still satisfied a `"tests/e2e" in
    stderr` check, because `set -e` then makes bash print
    `cd: …/repo/tests/e2e: No such file or directory` — the path contains the
    needle. The message being the script's own is the whole point of it.
    """
    result = _run(_throwaway_tree(tmp_path))
    assert result.returncode != 0, (
        "the script exited 0 with no tests/e2e to lint — a green tick that "
        f"checked nothing.\nstdout={result.stdout!r}\nstderr={result.stderr!r}"
    )
    assert "[A-13]" in result.stderr and "refusing" in result.stderr, (
        "the failure came from somewhere other than the script's own guard; a "
        "reader gets a bare `cd:` error and no idea what was supposed to run."
        f"\nstderr={result.stderr!r}"
    )


@pytest.mark.skipif(_BASH is None, reason="bash is required to run the script")
def test_missing_eslint_fails_and_names_the_remedy(tmp_path: Path) -> None:
    """⛔ Fail-closed, and say what to run.

    Both halves matter. The exit code is the guard; the message is why the
    guard survives contact with a developer. What every fresh `git worktree
    add` produced before #1428 was a bare `eslint: not found`, which names no
    remedy and reads as a broken checkout — and a check that looks broken gets
    switched off rather than fixed.
    """
    root = _throwaway_tree(tmp_path)
    (root / "tests" / "e2e").mkdir(parents=True)

    result = _run(root)
    assert result.returncode != 0, (
        "the script exited 0 with no eslint installed — it reported success "
        "for specs nothing had looked at."
    )
    assert "[A-13]" in result.stderr and "npm ci" in result.stderr, (
        "the failure does not tell the reader what to run; that is the whole "
        f"difference #1428 made.\nstderr={result.stderr!r}"
    )
    # The message must not offer skipping as an option: an error that names its
    # own bypass teaches the bypass.
    assert not re.search(r"--no-verify|SKIP=", result.stderr), (
        "the failure message names a way to skip the check. Do not put the "
        "bypass in the error text; a reader who wants it will find it, and a "
        "reader who does not should never see it suggested."
    )


def _install_stub(bin_dir: Path, name: str, body: str) -> None:
    path = bin_dir / name
    path.write_text(body, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


@pytest.mark.skipif(_BASH is None, reason="bash is required to run the script")
def test_a_correctly_installed_tree_exits_zero(tmp_path: Path) -> None:
    """⛔ The negative control. Without it, `exit 1` would satisfy this file.

    Stubs stand in for eslint and npm so the case measures the SCRIPT's
    decision — whether it reaches the lint and honours its exit code — rather
    than eslint's opinion of some fixture, which is covered where it belongs
    (`tests/e2e/eslint.config.mjs` plus the CI job that runs the real thing).
    """
    root = _throwaway_tree(tmp_path)
    e2e = root / "tests" / "e2e"
    (e2e / "node_modules" / ".bin").mkdir(parents=True)
    (e2e / "node_modules" / ".bin" / "eslint").write_text(
        "#!/usr/bin/env bash\nexit 0\n", encoding="utf-8", newline="\n"
    )

    bin_dir = tmp_path / "stub-bin"
    bin_dir.mkdir()
    _install_stub(bin_dir, "npm", '#!/usr/bin/env bash\necho "stub npm $*"\nexit 0\n')

    result = _run(root, extra_path=bin_dir)
    assert result.returncode == 0, (
        "a correctly installed tree was rejected. This case exists so that a "
        "script which simply always fails cannot pass this file.\n"
        f"stdout={result.stdout!r}\nstderr={result.stderr!r}"
    )


@pytest.mark.skipif(_BASH is None, reason="bash is required to run the script")
def test_a_failing_lint_is_propagated(tmp_path: Path) -> None:
    """The script must not swallow the linter's verdict.

    ``exec`` makes this true by construction today, which is precisely why it
    needs pinning: replacing that line with anything that returns its own
    status is a one-token edit, and a blind review has already shown that the
    rest of the suite does not notice.
    """
    root = _throwaway_tree(tmp_path)
    e2e = root / "tests" / "e2e"
    (e2e / "node_modules" / ".bin").mkdir(parents=True)
    (e2e / "node_modules" / ".bin" / "eslint").write_text(
        "#!/usr/bin/env bash\nexit 1\n", encoding="utf-8", newline="\n"
    )

    bin_dir = tmp_path / "stub-bin"
    bin_dir.mkdir()
    _install_stub(
        bin_dir, "npm", '#!/usr/bin/env bash\necho "stub npm rejects" >&2\nexit 1\n'
    )

    result = _run(root, extra_path=bin_dir)
    assert result.returncode != 0, (
        "the linter rejected the specs and the script still exited 0 — the "
        "one failure mode that turns this whole arrangement into decoration."
    )


if __name__ == "__main__":  # pragma: no cover
    sys.exit(pytest.main([__file__, "-v"]))


# ── #1449: nothing may replace the config's reporter list ────────────────────

_PLAYWRIGHT_CONFIG = _REPO_ROOT / "tests/e2e/playwright.config.ts"
_PARKED_REPORTER = "./reporters/parked-tests.ts"


# A run step that may start the runner: names playwright, or runs an npm test
# script while in tests/e2e (by working-directory or a `cd` in the step).
_NPM_TEST = re.compile(r"\bnpm\s+(?:t|test|run\s+test(?::[\w:-]+)?)\b")
# What replaces the config's reporter list: a --reporter flag, or a different
# config file altogether (-c / --config).
_DROPS_REPORTER = re.compile(r"(?:^|\s)(?:--reporter\b|--config\b|-c(?:\s|=|$))")


def _playwright_invocations(workflows_dir: Path | None = None,
                            package_json: Path | None = None,
                            ) -> list[tuple[str, str]]:
    """(where, command) for every place that may start the Playwright runner.

    Whitespace is collapsed first, so `npx playwright  test` is still seen.
    """
    workflows_dir = workflows_dir or _REPO_ROOT / ".github" / "workflows"
    package_json = package_json or _REPO_ROOT / "tests/e2e/package.json"
    found: list[tuple[str, str]] = []
    for path in sorted(workflows_dir.glob("*.y*ml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for job_id, job in (doc.get("jobs") or {}).items():
            for step in (job or {}).get("steps") or []:
                run = " ".join(str((step or {}).get("run") or "").split())
                wd = str((step or {}).get("working-directory") or "")
                in_e2e = wd.rstrip("/").endswith("tests/e2e") or "tests/e2e" in run
                if "playwright" in run or (in_e2e and _NPM_TEST.search(run)):
                    found.append((f"{path.name}::{job_id}", run))
    pkg = json.loads(package_json.read_text(encoding="utf-8"))
    for name, cmd in (pkg.get("scripts") or {}).items():
        cmd = " ".join(cmd.split())
        if "playwright" in cmd:
            found.append((f"{package_json.name}::{name}", cmd))
    return found


def _overriding(found: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(w, c) for w, c in found if _DROPS_REPORTER.search(c)]


def test_no_playwright_invocation_replaces_the_reporter_list():
    """`--reporter`, `-c` or `--config` replaces the config's reporter list.

    That list carries parked-tests, which fails a run whose skipped / fixme /
    fail-expected test declares no issue (#1449); dropping it on a command
    line turns the gate off with every check still green.
    """
    found = _playwright_invocations()
    # The CI smoke run lives in ci.yml since #1428 (`smoke-tests-run`).
    assert any(w == "ci.yml::smoke-tests-run" for w, _c in found), (
        "found no Playwright invocation in ci.yml::smoke-tests-run — this scan "
        f"stopped seeing the CI run, so it checks nothing: {found}")
    overriding = _overriding(found)
    assert not overriding, (
        "these Playwright invocations pass --reporter / -c / --config, which "
        "replaces playwright.config.ts's reporter list and drops "
        f"{_PARKED_REPORTER}: {overriding}")


@pytest.mark.parametrize("run, wd", [
    ("cd tests/e2e && npm test -- --reporter=dot", ""),
    ("npx playwright  test --reporter=dot", ""),
    ("npm run test:critical -- --reporter=dot", "tests/e2e"),
    ("npm t -- --reporter=dot", "tests/e2e"),
    ("npx playwright test -c other.config.ts", ""),
    ("npx playwright test --config=other.config.ts", ""),
])
def test_the_invocation_scan_sees_each_spelling(tmp_path, run, wd):
    """#1449 review measured each of these slipping past the first version."""
    wf = tmp_path / "wf"
    wf.mkdir()
    step = {"run": run, **({"working-directory": wd} if wd else {})}
    (wf / "x.yml").write_text(yaml.safe_dump({"jobs": {"j": {"steps": [step]}}}),
                              encoding="utf-8")
    pkg = tmp_path / "package.json"
    pkg.write_text('{"scripts": {}}', encoding="utf-8")
    found = _playwright_invocations(wf, pkg)
    assert found and _overriding(found), (run, wd, found)


def test_the_invocation_scan_leaves_plain_runs_alone(tmp_path):
    wf = tmp_path / "wf"
    wf.mkdir()
    (wf / "x.yml").write_text(yaml.safe_dump({"jobs": {"j": {"steps": [
        {"run": "npm test -- --workers=4", "working-directory": "tests/e2e"},
        {"run": "npx playwright test --update-snapshots --grep @visual"}]}}}),
        encoding="utf-8")
    pkg = tmp_path / "package.json"
    pkg.write_text('{"scripts": {"test": "playwright test"}}', encoding="utf-8")
    found = _playwright_invocations(wf, pkg)
    assert len(found) == 3 and not _overriding(found), found


def _reporter_branches(config_text: str) -> tuple[str, str]:
    """The CI and local reporter lists of playwright.config.ts, comments removed.

    Counting the name in the whole file would still pass with one entry
    commented out, or with both in one branch (CodeRabbit on #4968).
    """
    code = re.sub(r"/\*.*?\*/", "", config_text, flags=re.S)
    code = re.sub(r"(?m)//.*$", "", code)
    shape = ("playwright.config.ts no longer has the shape "
             "`reporter: process.env.CI ? [...] : [...]`; update this reader")
    m = re.search(r"reporter:\s*process\.env\.CI\s*\?\s*", code)
    assert m, shape

    def bracketed(at: int) -> tuple[str, int]:
        assert code[at] == "[", shape
        depth = 0
        for i in range(at, len(code)):
            depth += {"[": 1, "]": -1}.get(code[i], 0)
            if depth == 0:
                return code[at:i + 1], i + 1
        raise AssertionError(shape)

    ci, end = bracketed(m.end())
    sep = re.match(r"\s*:\s*", code[end:])
    assert sep, shape
    local, _ = bracketed(end + sep.end())
    return ci, local


def test_the_reporter_branch_reader_sees_each_branch_separately():
    ci, local = _reporter_branches(
        "reporter: process.env.CI\n"
        "  ? [['list'], ['./a.ts'], /* ['./b.ts'] */]\n"
        "  : [['html'], ['./b.ts']],\n")
    assert "./a.ts" in ci and "./b.ts" not in ci
    assert "./b.ts" in local and "./a.ts" not in local


@pytest.mark.parametrize("reporter", [_PARKED_REPORTER,
                                      "./reporters/csp-guard.ts"])
def test_each_runtime_reporter_is_on_both_config_branches(reporter: str):
    """#1449 parked-tests and #4961 csp-guard judge what the runner did; the
    behavioural tests run only the CI branch, so the local one is pinned here."""
    ci, local = _reporter_branches(
        _PLAYWRIGHT_CONFIG.read_text(encoding="utf-8"))
    for name, branch in (("CI", ci), ("local", local)):
        assert f"['{reporter}']" in branch, (
            f"{reporter} is missing from the {name} reporter list of "
            "playwright.config.ts")
