#!/usr/bin/env python3
"""A-13, end to end: a parked spec must make the real chain exit non-zero (#1446).

WHY THIS FILE EXISTS
--------------------
``tests/lint/test_e2e_spec_lint.py`` used to guard the links BELOW the script —
``package.json``'s ``lint``, eslint's ``ignores`` / ``files``, the rule's
options — by reading each setting and asserting a property of it. Five rounds
of blind review walked through that one shape five times, each time with a
new spelling (``eslint . || exit 0``, ``eslint one.spec.ts``, an ignore on the
bracket's own line, a second config object, ``files`` narrowed, the options
object emptied), and every one of them was proven the same way: inject a
``test.fixme()``, run the real script, watch it exit 0. The owner stopped the
enumeration (#1446, 2026-09-28) and asked for that proof to BE the test.

So this file does not read the configuration. It runs it:

* a throwaway repo-shaped tree receives a byte-for-byte copy of the real
  ``tests/e2e`` (minus the specs and the artefact directories) and of
  ``scripts/tools/lint/e2e_spec_lint.sh`` at the same relative path — the
  script derives the repo root from its own location;
* ``node_modules`` is a symlink to the real install, so the eslint, plugin and
  parser are exactly the ones the config resolves in the repo;
* a spec with a RANDOM name and a parked test is injected, the real script
  runs, and the exit status plus a mention of that file are asserted.

Any link in the chain that stops the parked test from reporting — the script,
npm's ``lint``, an ignore, a files narrowing, the rule's options, a second
config file that takes precedence — turns the injected case green, without
this file having to know which link it was. The random name is what keeps a
targeted exemption (an ignore for one filename) from satisfying it.

The cases are PAIRED. A tree holding one legitimate spec must exit ZERO;
without that, ``exit 1`` as the script's whole body, or a config eslint cannot
load, would satisfy every "must fail" case here. The output-mentions-the-file
assertion is the same idea from the other side: a non-zero exit for some
unrelated reason (a missing module, a syntax error in the config) does not
count as catching the spec.

⛔ WHERE IT RUNS, AND THE GAP THAT LEAVES
----------------------------------------
It needs ``tests/e2e/node_modules``, which is gitignored. Absent, the cases
SKIP — and a skip here is not a pass, so ``VIBE_REQUIRE_E2E_ESLINT=1`` turns
the skip into a failure. The execution point that sets it is the ``E2E Spec
Lint (A-13)`` job in ``.github/workflows/playwright.yml``, right after its
``npm ci``; ``test_e2e_spec_lint.py`` (collected by Python Tests on every PR)
asserts that step exists, carries the variable, has no ``if:`` /
``continue-on-error`` and that the workflow's triggers cover this file.

``playwright.yml`` carries no ``paths:`` since #3756, so every pull request
starts it — one that only edits ``.pre-commit-config.yaml`` or the Makefile
included. Those two entry points are still not something this file can see;
``test_all_three_entry_points_run_the_one_script`` guards them.
"""
from __future__ import annotations

import os
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest
from _platform_fs import symlink_or_skip  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[2]
# Literal paths: verify_diff.py maps sources to tests by scanning for them.
_SCRIPT_REL = "scripts/tools/lint/e2e_spec_lint.sh"
_SCRIPT = _REPO_ROOT / "scripts/tools/lint/e2e_spec_lint.sh"
_E2E = _REPO_ROOT / "tests/e2e"
_REAL_NODE_MODULES = _E2E / "node_modules"

REQUIRE_ENV = "VIBE_REQUIRE_E2E_ESLINT"

_BASH = shutil.which("bash")
_NPM = shutil.which("npm")

# Things that are not part of what `npm run lint` reads and would only make the
# copy slow or wrong: the install itself (symlinked instead), run artefacts, and
# the visual baselines (LFS payload, eslint never opens them).
_NOT_COPIED = ("node_modules", "playwright-report", "test-results",
               "blob-report", "*-snapshots")


def _require() -> bool:
    return os.environ.get(REQUIRE_ENV) == "1"


def _missing_prerequisite() -> str | None:
    if _BASH is None:
        return "bash is not on PATH"
    if _NPM is None:
        return "npm is not on PATH"
    if not (_REAL_NODE_MODULES / ".bin" / "eslint").exists():
        return ("tests/e2e/node_modules/.bin/eslint is missing — run "
                "`cd tests/e2e && npm ci`")
    return None


@pytest.fixture(scope="module", autouse=True)
def _prerequisites() -> None:
    missing = _missing_prerequisite()
    if missing is None:
        return
    msg = (f"{missing}; the A-13 chain was NOT exercised — a skip here is not "
           "a pass")
    if _require():
        pytest.fail(f"{msg} ({REQUIRE_ENV}=1)")
    pytest.skip(msg)


def _is_spec(name: str) -> bool:
    return ".spec." in name


def _tree(tmp_path: Path) -> Path:
    """A repo-shaped tree: the real script, the real tests/e2e minus its specs.

    ⛔ Copied, not rewritten. Everything under tests/e2e that is not a spec or
    an artefact comes along — package.json, eslint.config.*, tsconfig, any
    config somebody adds later — so a change to how `npm run lint` behaves
    reaches this tree without anybody having to teach this file about it.
    """
    root = tmp_path / "repo"
    (root / "scripts/tools/lint").mkdir(parents=True)
    shutil.copy2(_SCRIPT, root / _SCRIPT_REL)

    ignore_artefacts = shutil.ignore_patterns(*_NOT_COPIED)

    def _ignore(directory: str, names: list[str]) -> set[str]:
        return set(ignore_artefacts(directory, names)) | {
            n for n in names
            if _is_spec(n) and (Path(directory) / n).is_file()}

    e2e = root / "tests/e2e"
    shutil.copytree(_E2E, e2e, ignore=_ignore, symlinks=True)
    symlink_or_skip(_REAL_NODE_MODULES.resolve(), e2e / "node_modules", target_is_directory=True)
    return root


_LEGIT_SPEC = """\
import { test, expect } from './fixtures/portal-test';

test('a spec with nothing parked', async () => {
  expect(1 + 1).toBe(2);
});
"""

# Not exhaustive on purpose: the rule's options are what decide which
# spellings report, and this file is not a second copy of that table. These are
# the spelling A-13 was written for and the two `.skip` shapes most often typed.
_PARKED = {
    "test.skip": "test.skip('parked', async () => {});\n",
    "test.skip(cond)": (
        "test('env', async ({ browserName }) => {\n"
        "  test.skip(browserName === 'webkit', 'env gate');\n"
        "});\n"),
    "test.describe.skip": (
        "test.describe.skip('parked', () => {\n"
        "  test('inner', async () => {});\n"
        "});\n"),
}


def _random_spec_name() -> str:
    # Random so that no ignore / files entry can name it in advance.
    return f"a13-probe-{secrets.token_hex(6)}.spec.ts"


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_BASH, str(root / _SCRIPT_REL)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


def _report(result: subprocess.CompletedProcess[str]) -> str:
    return (f"rc={result.returncode}\nstdout={result.stdout[-2000:]!r}\n"
            f"stderr={result.stderr[-2000:]!r}")


def test_a_tree_with_one_legitimate_spec_exits_zero(tmp_path: Path) -> None:
    """⛔ The negative control. Without it every case below is satisfiable by
    a chain that simply always fails — `exit 1` in the script, a config that
    no longer loads, a plugin that cannot be resolved."""
    root = _tree(tmp_path)
    (root / "tests/e2e/ok.spec.ts").write_text(
        _LEGIT_SPEC, encoding="utf-8", newline="\n")

    result = _run(root)
    assert result.returncode == 0, (
        "the real A-13 chain rejected a tree whose only spec parks nothing. "
        "Either the chain no longer runs cleanly on a correct tree, or it "
        "fails for everyone — in which case the cases that expect a failure "
        "prove nothing.\n" + _report(result))


@pytest.mark.parametrize("spelling", sorted(_PARKED))
def test_a_parked_spec_with_an_unforeseeable_name_fails_the_chain(
    tmp_path: Path, spelling: str,
) -> None:
    """Inject a parked test under a random name; the real script must fail on it.

    ⛔ Both assertions are needed. A non-zero exit alone is satisfied by a
    chain that broke for an unrelated reason; the file name in the output is
    what shows eslint reached THIS spec and reported it.
    """
    root = _tree(tmp_path)
    e2e = root / "tests/e2e"
    (e2e / "ok.spec.ts").write_text(_LEGIT_SPEC, encoding="utf-8", newline="\n")
    name = _random_spec_name()
    (e2e / name).write_text(
        "import { test } from './fixtures/portal-test';\n\n" + _PARKED[spelling],
        encoding="utf-8", newline="\n")

    result = _run(root)
    assert result.returncode != 0, (
        f"`{spelling}(…)` in {name} went through the real A-13 chain with exit "
        "0. Some link between the script and the rule has stopped reporting "
        "it — the script's exit, package.json's `lint`, an eslint ignore or "
        "files narrowing, the rule's options, or a config file that now takes "
        "precedence. This test does not say which on purpose; run the script "
        "against a spec like this one and read what eslint saw.\n"
        + _report(result))
    assert name in result.stdout + result.stderr, (
        f"the chain failed, but not on {name}: nothing in its output names the "
        "injected spec, so the failure came from somewhere else and says "
        "nothing about whether a parked test is caught.\n" + _report(result))


def test_every_real_spec_name_is_still_linted(tmp_path: Path) -> None:
    """Each real spec, with a `test.skip()` appended, must be reported by name.

    The random-name case above cannot see an exemption written for ONE
    existing file (an ignore entry naming `portal-home.spec.ts`). This one
    copies every real spec under its real path, appends a parked test to each,
    and requires the output to name all of them — one eslint run for the lot.
    """
    root = _tree(tmp_path)
    specs = sorted(p for p in _E2E.rglob("*.spec.*")
                   if p.is_file() and "node_modules" not in p.parts)
    assert specs, "no real specs found — this case would prove nothing"
    for spec in specs:
        rel = spec.relative_to(_E2E)
        dest = root / "tests/e2e" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        body = spec.read_text(encoding="utf-8")
        dest.write_text(
            body.rstrip("\n") + "\n\ntest.skip('a13 probe', async () => {});\n",
            encoding="utf-8", newline="\n")

    result = _run(root)
    assert result.returncode != 0, (
        "every real spec carried an appended `test.skip()` and the chain still "
        "exited 0.\n" + _report(result))
    # eslint prints absolute paths. Matched with the directory in front, because
    # bare names collide: `wizard.spec.ts` is a substring of
    # `deployment-wizard.spec.ts`, so a dropped `wizard.spec.ts` would hide.
    output = (result.stdout + result.stderr).replace("\\", "/")
    unreported = [rel for rel in (s.relative_to(_E2E).as_posix() for s in specs)
                  if f"tests/e2e/{rel}" not in output]
    assert not unreported, (
        f"{unreported} carried a parked test and eslint did not report them — "
        "they are exempted somewhere between the script and the rule, by name "
        "or by pattern.\n" + _report(result))


# ── #1449: fixme is allowed by the lint; the runner judges the register ──────

_DECLARED_FIXME = (
    "import { test } from './fixtures/portal-test';\n\n"
    "test('runs', async () => {});\n"
    "test.fixme('parked with its issue',\n"
    "  { annotation: { type: 'issue', description: '#1449' } }, async () => {});\n")


def test_a_declared_fixme_passes_the_lint(tmp_path: Path) -> None:
    """The form the policy offers for parking must not be a lint error."""
    root = _tree(tmp_path)
    (root / "tests/e2e/ok.spec.ts").write_text(
        _DECLARED_FIXME, encoding="utf-8", newline="\n")
    result = _run(root)
    assert result.returncode == 0, (
        "a declared `test.fixme(title, {annotation: issue}, fn)` failed the lint "
        "chain, so the one route #1449 leaves for parking is closed.\n"
        + _report(result))


# Spellings no lint rule can enumerate (#1449 review, each measured to pass
# eslint): the reporter must catch them from what the runner did.
_UNREGISTERED_PARKING = {
    "fixme without issue": "test.fixme('bare', async () => {});\n",
    "testInfo.skip": "test('t', async ({}, ti) => { ti.skip(); });\n",
    "alias": "const t = test;\nt('a', async () => { t.fixme(); });\n",
    "computed": "test('c', async () => { (test as any)['sk' + 'ip'](); });\n",
    "test.fail": "test.fail('f', async () => { throw new Error('x'); });\n",
    "issue not a number": (
        "test.fixme('n', { annotation: { type: 'issue', description: 'none' } },"
        " async () => {});\n"),
    "issue #0": (
        "test.fixme('z', { annotation: { type: 'issue', description: '#0' } },"
        " async () => {});\n"),
    # Registered only at run time: `--list` cannot see it, so it is outside
    # the register even though the annotation exists by the time the test ends.
    "issue pushed at run time": (
        "test('rt', async ({}, ti) => {\n"
        "  ti.annotations.push({ type: 'issue', description: '#1' });\n"
        "  ti.skip();\n});\n"),
}


def _run_playwright(root: Path, spec: str) -> subprocess.CompletedProcess[str]:
    """The real runner with the copied config's reporters, CI branch.

    ⛔ No `--reporter` flag: that would replace the config's list and drop the
    reporter under test. PW_WEBSERVER=off turns off the config's webServer;
    none of these specs open a page, so no browser or server is needed.
    """
    e2e = root / "tests/e2e"
    return subprocess.run(
        [str(e2e / "node_modules" / ".bin" / "playwright"), "test", spec],
        cwd=e2e, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
        env=dict(os.environ, CI="1", PW_WEBSERVER="off"))


def test_the_reporter_accepts_parked_tests_that_name_their_issue(
        tmp_path: Path) -> None:
    """⛔ The negative control for the cases below."""
    root = _tree(tmp_path)
    (root / "tests/e2e/ok.spec.ts").write_text(
        _DECLARED_FIXME, encoding="utf-8", newline="\n")
    result = _run_playwright(root, "ok.spec.ts")
    assert result.returncode == 0, _report(result)
    assert "[A-13]" not in result.stderr, _report(result)
    assert "[csp-guard]" not in result.stderr, _report(result)


@pytest.mark.parametrize("spelling", sorted(_UNREGISTERED_PARKING))
def test_the_reporter_fails_a_run_with_unregistered_parking(
        tmp_path: Path, spelling: str) -> None:
    root = _tree(tmp_path)
    name = _random_spec_name()
    (root / "tests/e2e" / name).write_text(
        "import { test } from './fixtures/portal-test';\n\n"
        "test('runs', async () => {});\n" + _UNREGISTERED_PARKING[spelling],
        encoding="utf-8", newline="\n")
    result = _run_playwright(root, name)
    assert result.returncode != 0, (
        f"`{spelling}` parked a test without a valid issue and the run still "
        "exited 0 — the parked-tests reporter is not in the config's reporter "
        "list, or no longer judges this shape.\n" + _report(result))
    assert "[A-13] parked test" in result.stderr and name in result.stderr, (
        "the run failed, but not through the parked-tests reporter naming this "
        "spec.\n" + _report(result))


def test_a_scratch_spec_is_neither_linted_nor_collected(tmp_path: Path) -> None:
    """`_*` is scratch (dev-rules §11): eslint ignores it, so the runner must
    not collect it either — before #1449 a `_x.spec.ts` holding `test.skip()`
    passed the lint and still ran (measured)."""
    root = _tree(tmp_path)
    e2e = root / "tests/e2e"
    (e2e / "ok.spec.ts").write_text(_LEGIT_SPEC, encoding="utf-8", newline="\n")
    (e2e / "nested").mkdir()
    (e2e / "nested" / "_deep.spec.ts").write_text(
        "import { test } from '../fixtures/portal-test';\n\ntest.skip('deep', async () => {});\n",
        encoding="utf-8", newline="\n")
    (e2e / "_dir").mkdir()
    (e2e / "_dir" / "x.spec.ts").write_text(
        "import { test } from '../fixtures/portal-test';\n\ntest.skip('in dir', async () => {});\n",
        encoding="utf-8", newline="\n")
    (e2e / "_scratch.spec.ts").write_text(
        "import { test } from './fixtures/portal-test';\n\n"
        "test.skip('scratch', async () => {});\n",
        encoding="utf-8", newline="\n")
    result = subprocess.run(
        [str(e2e / "node_modules" / ".bin" / "playwright"), "test", "--list"],
        cwd=e2e, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
        env=dict(os.environ, CI="1", PW_WEBSERVER="off"))
    assert result.returncode == 0, _report(result)
    assert "ok.spec.ts" in result.stdout, (
        "the listing did not show the control spec, so it proves nothing.\n"
        + _report(result))
    for hidden in ("_scratch.spec.ts", "_deep.spec.ts", "_dir"):
        assert hidden not in result.stdout, (
            f"the runner collected `{hidden}`, a `_` scratch path eslint never "
            "reads — the two ignore lists disagree.\n" + _report(result))
    lint = _run(root)
    assert lint.returncode == 0, (
        "the lint chain read a `_` scratch path (it holds a test.skip) — "
        "eslint.config.mjs and playwright.config.ts must ignore the same "
        "paths.\n" + _report(lint))
    assert "_scratch.spec.ts" not in result.stdout, (
        "the runner collected a `_*` scratch spec that eslint never reads — "
        "playwright.config.ts lost `testIgnore: ['**/_*']`.\n" + _report(result))


# A first attempt that fails and a retry that passes is not parking. CI runs
# with `retries: 1`; a hook or serial group failing once makes Playwright mark
# siblings failed or skipped on attempt 0 (#1449 review measured the reporter
# failing such a run under the A-13 message). Only the final attempt counts.
_FLAKY_NOT_PARKED = {
    "beforeAll fails once": (
        "test.describe('g', () => {\n"
        "  test.beforeAll(({}, ti) => { expect(ti.retry).toBe(1); });\n"
        "  test('one', async () => {});\n  test('two', async () => {});\n});\n"),
    "serial group fails once": (
        "test.describe('s', () => {\n"
        "  test.describe.configure({ mode: 'serial' });\n"
        "  test('a', async ({}, ti) => { expect(ti.retry).toBe(1); });\n"
        "  test('b', async () => {});\n});\n"),
}


@pytest.mark.parametrize("shape", sorted(_FLAKY_NOT_PARKED))
def test_a_retry_that_passes_is_not_reported_as_parking(
        tmp_path: Path, shape: str) -> None:
    root = _tree(tmp_path)
    (root / "tests/e2e/flaky.spec.ts").write_text(
        "import { test, expect } from './fixtures/portal-test';\n\n"
        + _FLAKY_NOT_PARKED[shape], encoding="utf-8", newline="\n")
    result = _run_playwright(root, "flaky.spec.ts")
    assert "flaky" in result.stdout, (
        "the probe did not produce a flaky run, so it proves nothing.\n"
        + _report(result))
    assert "[A-13]" not in result.stderr, _report(result)
    assert result.returncode == 0, _report(result)


# ── #4961: every passing test ran under the shipped CSP ─────────────────────
# fixtures/portal-test.ts puts the portal's CSP on every page and fails the
# test on a violation, but only for tests declared with ITS `test`. The rule
# is runtime (reporters/csp-guard.ts reads the annotation the fixture adds);
# eslint's `no-restricted-imports` is commit-time feedback for the usual
# breach. Both are exercised here the same way as A-13: run the real chain.

def test_a_spec_importing_playwright_directly_fails_the_lint(
        tmp_path: Path) -> None:
    root = _tree(tmp_path)
    e2e = root / "tests/e2e"
    (e2e / "ok.spec.ts").write_text(_LEGIT_SPEC, encoding="utf-8", newline="\n")
    name = _random_spec_name()
    (e2e / name).write_text(
        "import { test } from '@playwright/test';\n\n"
        "test('bypasses the CSP fixture', async () => {});\n",
        encoding="utf-8", newline="\n")
    result = _run(root)
    assert result.returncode != 0, (
        f"{name} imports `test` from '@playwright/test' and the lint chain "
        "exited 0 — the no-restricted-imports entry of eslint.config.mjs no "
        "longer reaches specs.\n" + _report(result))
    assert name in result.stdout + result.stderr and "#4961" in result.stdout, (
        "the chain failed, but not on the injected spec through the #4961 "
        "rule.\n" + _report(result))


# Ways round the fixture that no import rule on specs can see; the reporter
# must catch each from what the runner did.
_CSP_BYPASS = {
    "direct import": "import { test } from '@playwright/test';\n",
    # tests/e2e is an ES module package, so a bare require() never runs; the
    # CommonJS way round it there is createRequire.
    "require": ("import { createRequire } from 'node:module';\n"
                "const { test } = createRequire(import.meta.url)"
                "('@playwright/test');\n"),
    "helper module": "import { test } from './fixtures/_bypass-helper';\n",
}


@pytest.mark.parametrize("spelling", sorted(_CSP_BYPASS))
def test_the_csp_reporter_fails_a_passing_test_that_bypassed_the_fixture(
        tmp_path: Path, spelling: str) -> None:
    root = _tree(tmp_path)
    e2e = root / "tests/e2e"
    (e2e / "fixtures" / "_bypass-helper.ts").write_text(
        "export { test } from '@playwright/test';\n",
        encoding="utf-8", newline="\n")
    name = _random_spec_name()
    (e2e / name).write_text(
        _CSP_BYPASS[spelling] + "\ntest('passes unguarded', async () => {});\n",
        encoding="utf-8", newline="\n")
    result = _run_playwright(root, name)
    assert "1 passed" in result.stdout, (
        "the probe test did not pass, so the run says nothing about the "
        "reporter.\n" + _report(result))
    assert result.returncode != 0, (
        f"a test that took `test` by `{spelling}` passed without the CSP "
        "fixture and the run exited 0 — reporters/csp-guard.ts is not in the "
        "config's reporter list, or no longer judges this.\n" + _report(result))
    assert "[csp-guard]" in result.stderr and name in result.stderr, (
        "the run failed, but not through the csp-guard reporter naming this "
        "spec.\n" + _report(result))
