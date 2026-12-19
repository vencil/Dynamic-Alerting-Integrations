"""Anti-rot gate for BOTH mutation-pilot catalogs (Python + Go).

Why this exists (ROI refactor round 3): the nightly mutation pilot
applies each catalog entry by exact-string replacement. When a target
function is refactored, the entry's ``old`` string no longer matches,
``apply()`` raises, and the pilot records SETUP-FAIL — which the
nightly workflow historically swallowed (fail-open). Six Python
entries rotted this way without any PR going red.

This test is the fail-CLOSED half: it runs in the regular Python
Tests job (<1s, purely static — no pytest re-runs, no Go toolchain)
and asserts every ``Mutation.old`` appears EXACTLY ONCE in its target
file:

  - 0 matches  → catalog rot: the source was refactored; re-anchor
    the entry's ``old``/``new`` to the current code shape.
  - >1 matches → ambiguous injection point: add more context lines to
    the ``old`` string so the mutation lands deterministically.

So the PR that refactors a mutated function goes red HERE, at commit
time, instead of surfacing days later as a soft nightly SETUP-FAIL.

Note: ``tests/shared/test_go_mutation_pilot.py`` already carries a
same-shaped check for the Go catalog (plus Go-specific contract
tests); this file is the uniform two-pilot gate, so the Python
catalog — the one that actually rotted — gets identical coverage.
"""
from __future__ import annotations

import ast
import importlib.util
import re
import sys
from pathlib import Path

import pytest
from _pysource import parse_py

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_pilot(module_name: str):
    """Import a pilot module by file path.

    The pilots are underscore-prefixed on purpose (pytest must not
    collect them), so they can't be imported via the normal test
    package mechanism — mirror test_go_mutation_pilot.py's loader.
    """
    path = REPO_ROOT / "tests" / "shared" / f"{module_name}.py"
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


_py_pilot = _load_pilot("_mutation_pilot")
_go_pilot = _load_pilot("_go_mutation_pilot")

# (pilot module, base dir for target_file resolution, mutation, id)
_CASES = [
    pytest.param(
        _py_pilot.REPO_ROOT, m,
        id=f"py::{m.fn_name}::{m.label[:48]}",
    )
    for m in _py_pilot.MUTATIONS
] + [
    pytest.param(
        # Go mutations now span two modules (exporter, tenant-api); the base
        # dir for target_file resolution is the mutation's own module_dir, not
        # a single hard-coded GO_APP_DIR.
        m.module_dir(), m,
        id=f"go::{m.fn_name}::{m.label[:48]}",
    )
    for m in _go_pilot.MUTATIONS
]


@pytest.fixture(scope="module")
def file_cache():
    """Read each unique target file once per session, not per case."""
    cache: dict[Path, str] = {}

    def read(path: Path) -> str:
        if path not in cache:
            # ⛔ newline="" — read exactly what `Mutation.apply()` reads. With
            # universal-newline translation this fixture saw LF while apply()
            # saw CRLF, so a MULTI-LINE anchor could satisfy the "present
            # exactly once" lane here and still raise "old_string not found" in
            # the runner. Measured: one entry did exactly that. The lane is
            # supposed to be the early warning FOR that failure, so reading the
            # file differently from the thing it guards made it silently
            # inapplicable to every multi-line anchor on a CRLF checkout.
            with open(path, encoding="utf-8", newline="") as f:
                cache[path] = f.read()
        return cache[path]

    return read


class TestMutationCatalogAnchored:
    """Every catalog entry must anchor to the CURRENT source exactly once."""

    @pytest.mark.parametrize("base_dir,mutation", _CASES)
    def test_old_string_present_exactly_once(self, base_dir, mutation, file_cache):
        path = base_dir / mutation.target_file
        assert path.is_file(), (
            f"target file {mutation.target_file} not found "
            f"(mutation: {mutation.label})"
        )
        count = file_cache(path).count(mutation.old)
        assert count == 1, (
            f"old_string for {mutation.label!r} appears {count} times in "
            f"{mutation.target_file} (expected exactly 1).\n"
            "  0  → catalog rot: the source was refactored — re-anchor the\n"
            "       mutation's old=/new= to the current code shape\n"
            "       (tests/shared/_mutation_pilot.py or _go_mutation_pilot.py).\n"
            "  >1 → ambiguous injection point: widen the old= string with\n"
            "       surrounding context lines until it is unique."
        )

    @pytest.mark.parametrize("base_dir,mutation", _CASES)
    def test_old_differs_from_new(self, base_dir, mutation):
        # A no-op mutation would always "survive" and pollute the signal.
        assert mutation.old != mutation.new, (
            f"mutation {mutation.label!r} has identical old/new — no-op"
        )

    @pytest.mark.parametrize("base_dir,mutation", _CASES)
    def test_fn_name_contains_the_anchor(self, base_dir, mutation, file_cache):
        """⛔ ``fn_name`` must be the function the ``old`` anchor lives in.

        This is the SILENT half of catalog rot. When a refactor moves a loop
        into a new function but keeps the lines byte-identical, ``old`` still
        matches, the runner still injects, the nightly stays green — and only
        the ATTRIBUTION rots. A survivor triage then reads a dangling
        ``fn_name``, goes to a function that no longer holds the code, and the
        entry looks merely stale rather than wrong. Measured: this happened to
        three entries in one refactor, and none of the other three lanes
        (anchor / old!=new / kill_test) noticed.

        ⚠️ **Python entries only — 30 of the catalog's entries are Go and this
        lane does not see them.** Their runner checks that ``func <name>(``
        appears somewhere in the package, which catches a RENAME but not the
        rot this lane exists for (code moving into a different function in the
        same file, anchor still matching). So Go attribution is currently
        unguarded; stated here rather than left to be inferred from a skip.

        A ``fn_name`` naming something that is not a function definition (a
        module-level constant, say) is exempt — the field is documentation
        there. ⚠️ That exemption is also the cheapest way to silence this lane,
        so the skip message says so.
        """
        if mutation.target_file.endswith(".go"):
            pytest.skip("Go entries: see the docstring — attribution unguarded")
        src = file_cache(base_dir / mutation.target_file)
        if mutation.old not in src:
            pytest.skip("anchor already rotted — the old-string lane reports it")
        # ⛔ A LIST of spans per name, not a dict. Two functions may legitimately
        # share a name (one per class, or an `if sys.version_info` compat pair),
        # and a dict keeps only the last — which made this lane fail on three
        # measured-legal shapes AND print `Actually at: []` while the anchor sat
        # squarely inside a function of exactly that name.
        spans: "dict[str, list[tuple[int, int]]]" = {}
        for n in ast.walk(tree := ast.parse(src)):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Decorators belong to the function: an anchor on `@lru_cache`
                # is inside it for every purpose a triage cares about, but
                # `n.lineno` points at the `def`.
                lo = min([n.lineno] + [d.lineno for d in n.decorator_list])
                spans.setdefault(n.name, []).append((lo, n.end_lineno))
        del tree
        if mutation.fn_name not in spans:
            pytest.skip(
                f"{mutation.fn_name!r} is not a function definition in "
                f"{mutation.target_file} — out of this lane's scope. ⚠️ Renaming "
                f"fn_name to a non-function is therefore the cheapest way to "
                f"silence this check; that is not a fix.")
        anchor_line = src[:src.index(mutation.old)].count("\n") + 1
        ok = any(lo <= anchor_line <= hi for lo, hi in spans[mutation.fn_name])
        assert ok, (
            f"attribution rot: {mutation.label!r} anchors at "
            f"{mutation.target_file}:{anchor_line}, but fn_name="
            f"{mutation.fn_name!r} spans {spans[mutation.fn_name]}. The code "
            f"moved and the entry followed it only by accident (`old` still "
            f"matched), so a survivor triage would be sent to the wrong "
            f"function. Actually at: "
            f"{sorted(n for n, ss in spans.items() for lo, hi in ss if lo <= anchor_line <= hi)}"
        )


class TestKillTargetsExist:
    """The OTHER half of catalog rot: a stale kill-test reference.

    A deleted/renamed test file makes pytest exit with a usage error
    (rc=4) while running ZERO tests — which the pre-2026-07 pilots
    counted as CAUGHT (rc != 0), i.e. a fake kill. Three parse_commit
    entries pointed at a test file deleted in PR #350 for months this
    way. The pilots now bin rc∉{0,1} as SETUP-FAIL at run time; this
    gate catches the stale reference statically at PR time.

    Validation depth per pilot:
      - Python: test_file is a space-separated list of pytest paths —
        assert every token is an existing FILE.
      - Go: test_target is a `go test` package selector (`./...`,
        `./pkg/config/...`, `./internal/rbac/...`), not a file — assert the
        selector's base DIRECTORY exists under the mutation's module root
        (module_dir: exporter vs tenant-api), filesystem level only; which
        packages the pattern expands to is go-toolchain territory that a
        static Python test can't see.
    """

    @pytest.mark.parametrize(
        "mutation",
        _py_pilot.MUTATIONS,
        ids=[f"py::{m.fn_name}::{m.label[:48]}" for m in _py_pilot.MUTATIONS],
    )
    def test_python_test_files_exist(self, mutation):
        for token in mutation.test_file.split():
            assert (_py_pilot.REPO_ROOT / token).is_file(), (
                f"kill-test reference {token!r} (mutation {mutation.label!r}) "
                "does not exist — pytest would rc=4 with zero tests run, "
                "which the old runner mis-counted as CAUGHT. Re-point "
                "test_file to the surviving test scope."
            )

    @pytest.mark.parametrize(
        "mutation",
        _go_pilot.MUTATIONS,
        ids=[f"go::{m.fn_name}::{m.label[:48]}" for m in _go_pilot.MUTATIONS],
    )
    def test_go_test_target_dirs_exist(self, mutation):
        selector = mutation.test_target
        assert selector.startswith("./"), (
            f"test_target {selector!r} is not a ./-rooted package selector"
        )
        base = selector[2:]
        if base.endswith("..."):
            base = base[:-3]
        base = base.rstrip("/")
        # Selector is resolved from the mutation's module root (module_dir),
        # not a single hard-coded GO_APP_DIR — tenant-api entries live in a
        # different Go module than the exporter entries.
        module_dir = mutation.module_dir()
        target_dir = module_dir / base if base else module_dir
        assert target_dir.is_dir(), (
            f"test_target {selector!r} (mutation {mutation.label!r}) points "
            f"at a non-existent directory {target_dir} — `go test` would "
            "fail with a matched-no-packages error instead of running the "
            "kill suite."
        )


def _go_selector_dir(mutation) -> tuple:
    """Resolve a Go mutation's test_target selector to (dir, recursive)."""
    base = mutation.test_target[2:]  # strip "./" (shape asserted elsewhere)
    recursive = base.endswith("...")
    if recursive:
        base = base[:-3]
    base = base.rstrip("/")
    module_dir = mutation.module_dir()
    return (module_dir / base if base else module_dir), recursive


_KILL_TEST_CASES = [
    pytest.param(
        "py", m, id=f"py::{m.fn_name}::{m.kill_test}",
    )
    for m in _py_pilot.MUTATIONS if m.kill_test
] + [
    pytest.param(
        "go", m, id=f"go::{m.fn_name}::{m.kill_test}",
    )
    for m in _go_pilot.MUTATIONS if m.kill_test
]


class TestKillTestNamesAnchored:
    """Third catalog-rot half: the NAMED kill-test attribution.

    A mutation's ``kill_test`` names the test observed red when the entry
    was injection-verified — the rot-triage handle ("this survivor/rot maps
    to THAT test"). Unlike ``old`` (whose drift breaks apply()) and
    ``test_target`` (whose drift breaks the runner), a renamed kill test
    keeps the nightly GREEN while the attribution silently rots into a
    dangling name. This lane pins it statically: a non-None kill_test must
    exist as a test definition within the entry's kill scope —

      - Python: a (sync or async) function DEFINITION named <name> in one of
        the mutation's test_file files, collected via ast — not a substring
        scan, so a name that survives only inside a comment/docstring cannot
        satisfy the gate;
      - Go: a line-anchored ``^func <name>(`` definition in a *_test.go under
        the test_target selector's directory (recursive for ``...``
        selectors). Line-anchoring rejects the same comment trick (`// func
        TestX(` never starts a line at column 0 in gofmt'ed code; Go test
        funcs are always top-level).

    kill_test=None entries (historical batches verified at file/package
    scope without per-test attribution) are exempt by construction — the
    field's doc comment in each pilot explains when to backfill.
    """

    @pytest.mark.parametrize("kind,mutation", _KILL_TEST_CASES)
    def test_kill_test_definition_exists(self, kind, mutation):
        if kind == "py":
            files = [_py_pilot.REPO_ROOT / t for t in mutation.test_file.split()]

            def defines(path: Path) -> bool:
                tree = parse_py(path)
                return any(
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == mutation.kill_test
                    for node in ast.walk(tree)
                )

            shape = f"def {mutation.kill_test}(...)"
        else:
            target_dir, recursive = _go_selector_dir(mutation)
            glob_pat = "*_test.go"
            files = sorted(
                target_dir.rglob(glob_pat) if recursive else target_dir.glob(glob_pat)
            )
            # Go tests are package-level funcs; methods never appear as tests.
            func_re = re.compile(
                rf"^func {re.escape(mutation.kill_test)}\(", re.MULTILINE
            )

            def defines(path: Path) -> bool:
                return bool(func_re.search(path.read_text(encoding="utf-8")))

            shape = f"func {mutation.kill_test}("
        assert files, (
            f"kill scope for {mutation.label!r} contains no test files — "
            "the kill_test attribution cannot be anchored"
        )
        assert any(defines(f) for f in files), (
            f"kill_test {mutation.kill_test!r} (mutation {mutation.label!r}) "
            f"not found as a real definition ({shape}) in the entry's kill "
            "scope. The test was renamed/moved — re-point kill_test to the "
            "surviving name (re-run the injection if unsure which test kills "
            "it now), so the rot-triage attribution doesn't silently dangle."
        )
