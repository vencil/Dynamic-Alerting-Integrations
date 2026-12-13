#!/usr/bin/env python3
"""Tests for check_cli_default_drift (#1556).

⛔ The load-bearing tests here are the ones that PLANT a defect. "the repo is
clean" is satisfied by any change that scans less — a narrower doc list, a
header shape that stops being recognised, a literal test that starts returning
None. Every such change produces the same green as a genuinely clean tree.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_cli_default_drift.py"


def _load():
    sys.path.insert(0, str(SCRIPT.parent))
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "tools"))
    spec = importlib.util.spec_from_file_location("check_cli_default_drift", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


mod = _load()

_FAKE_DEFAULTS = {
    "widget": {"--rounds": 10, "--ratio": 0.001, "--dir": "conf.d",
               "--flagless": False, "--from-env": None},
}


def _doc(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "fake-cli-reference.md"
    p.write_text("#### widget\n\n**選項**\n\n"
                 "| 選項 | 說明 | 預設值 |\n|------|------|--------|\n" + body,
                 encoding="utf-8")
    return p


class TestPlantedDefects:
    """The detector must actually detect."""

    @pytest.mark.parametrize("row,flag", [
        ("| `--rounds <N>` | rounds | `0` |\n", "--rounds"),
        ("| `--ratio <R>` | ratio | `5` |\n", "--ratio"),
        ("| `--dir <PATH>` | dir | `elsewhere` |\n", "--dir"),
        ("| `--flagless` | toggle | true |\n", "--flagless"),
    ])
    def test_a_wrong_default_is_reported(self, tmp_path, row, flag):
        findings, stats, _, _bh = mod.scan((_doc(tmp_path, row),), _FAKE_DEFAULTS)
        assert [f.flag for f in findings] == [flag], (
            f"planted a wrong default for {flag} and the checker did not "
            f"report it (stats={stats}). A checker that cannot fail on a "
            f"known-bad input proves nothing about the real tree.")

    @pytest.mark.parametrize("row", [
        "| `--rounds <N>` | rounds | `10` |\n",
        "| `--ratio <R>` | ratio | `0.001` |\n",
        "| `--dir <PATH>` | dir | `./conf.d/` |\n",   # ./ and / are presentation
        "| `--flagless` | toggle | false |\n",
    ])
    def test_a_correct_default_is_not_reported(self, tmp_path, row):
        findings, stats, _, _bh = mod.scan((_doc(tmp_path, row),), _FAKE_DEFAULTS)
        assert findings == [], (
            f"false positive on a correct row: {findings}. A checker that "
            f"cries wolf gets its scan surface narrowed by the next person "
            f"who needs to ship.")
        assert stats["scored"] == 1


class TestNotScoredIsDisclosedNotCounted:

    @pytest.mark.parametrize("cell", ["（全部）", "stdout", "(interactive prompt)",
                                      "-", "—", "`$PROMETHEUS_URL` 或 `x`"])
    def test_prose_cells_are_counted_not_silently_passed(self, tmp_path, cell):
        row = f"| `--dir <PATH>` | dir | {cell} |\n"
        findings, stats, _, _bh = mod.scan((_doc(tmp_path, row),), _FAKE_DEFAULTS)
        assert findings == []
        assert stats["scored"] == 0, "a prose cell must not be scored"
        assert stats["doc_prose"] == 1, (
            "a prose cell must land in doc_prose so the report can say how "
            "much it did NOT look at; silently dropping it turns 'cannot see' "
            "into 'checked'.")

    def test_env_dependent_default_is_not_scored(self, tmp_path):
        row = "| `--from-env <URL>` | url | `http://x` |\n"
        findings, stats, _, _bh = mod.scan((_doc(tmp_path, row),), _FAKE_DEFAULTS)
        assert findings == []
        assert stats["actual_not_literal"] == 1


class TestUnknownHeaderFailsLoud:

    def test_a_flag_row_under_an_unmapped_header_is_an_error(self, tmp_path):
        p = tmp_path / "fake.md"
        p.write_text("#### widget\n\n| 旗標 | 敘述 | 出廠值 |\n"
                     "|------|------|--------|\n"
                     "| `--rounds <N>` | rounds | `0` |\n", encoding="utf-8")
        findings, _stats, notes, _bh = mod.scan((p,), _FAKE_DEFAULTS)
        assert findings == []
        hard = [n for n in notes if not n.startswith("unscoreable:")]
        assert hard, (
            "a flag row under a header this checker does not recognise was "
            "skipped silently. Renaming a table header would then remove that "
            "table from the scan with nothing going red anywhere.")
        assert "旗標" in hard[0]

    def test_the_known_headers_are_not_all_the_same_column(self):
        """The pin exists because the columns are not in a fixed order."""
        cols = set(mod._HEADER_DEFAULT_COL.values())
        assert cols == {1, 2}, (
            "if every mapped header put the default in the same column the "
            "header pin would be redundant; it is not — `| Flag | 預設 | 說明 |` "
            "puts it in the middle. Positional parsing reads the description "
            "as the default there.")


class TestRealRepo:

    def test_the_shipped_docs_have_no_comparable_drift(self):
        findings, stats, notes, by_header = mod.scan()
        assert findings == [], "\n".join(
            f"{f.doc}:{f.line} {f.command} {f.flag}: doc {f.documented} "
            f"vs argparse {f.actual}" for f in findings)
        # ⛔ Floor on rows this check can actually falsify, not on rows read.
        # Reading more rows while scoring none is exactly the failure mode.
        assert stats["scored"] >= 100, (
            f"only {stats['scored']} rows are comparable. A collapse here "
            f"means the checker stopped understanding the tables, not that "
            f"the tables got simpler.\n"
            f"⚠️ This floor has a large cushion by design and CANNOT see a "
            f"partial collapse — blind review removed 8 subcommands (44% of "
            f"the comparable rows) and stayed above it. What sees that is the "
            f"accounting identity in `_scan_surface_faults`, which is inside "
            f"the check and therefore reaches CI. This floor only catches a "
            f"near-total one.")
        assert stats["matched"] == stats["scored"]
        # The binary-wrapper dispatchers own their flags in Go.
        unscoreable = {n.split()[1] for n in notes if n.startswith("unscoreable:")}
        assert unscoreable == {"guard", "parser"}, (
            f"the set of subcommands this checker cannot introspect changed: "
            f"{sorted(unscoreable)}. If a subcommand joined that set because "
            f"its import broke, every one of its documented defaults left the "
            f"scan surface — and the check would still be green.")

    def test_the_set_of_productive_header_shapes_is_pinned(self):
        """Which header shapes actually yield comparisons — pinned, not floored.

        ⛔ Measured: flipping the default-column index of one header shape from
        1 to 2 left all 19 tests green. Those rows simply started reading the
        description cell, landed in `doc_prose`, and the global scored count
        stayed above any floor. A total cannot see one shape going blind; the
        set can.

        ⚠️ One mapped shape appears in the docs and legitimately scores zero,
        so it is NOT in this set and a column-index error in it would go
        unnoticed here (disclosed rather than papered over):
          ('Flag','預設','說明')   — `guard` tables; flags owned by the Go binary
        ('Flag','Default','Purpose') was the second until its only tables
        went with a retired Go-wrapper subcommand (#4228), and its mapping
        with them. ('參數','說明','預設') — `init` — used to be another: its listed flags
        all had a None default until #3110 added `--namespace` and
        `--config-source` to that table.
        """
        _f, _st, _n, by_header = mod.scan()
        productive = {k for k, v in by_header.items() if v > 0}
        assert productive == {
            ("選項", "說明", "預設值"),
            ("Option", "Description", "Default"),
            ("參數", "說明", "預設值"),
            ("Parameter", "Description", "Default"),
            ("Flag", "Default", "說明"),
            ("Flag", "Default", "Description"),
            ("參數", "用途", "預設"),
            ("參數", "說明", "預設"),
            ("Argument", "Description", "Default"),
            ("Parameter", "Purpose", "Default"),
        }, (
            f"the set of header shapes yielding comparisons changed: "
            f"{sorted(productive)}. A shape dropping out means its rows are "
            f"being read from the wrong column or stopped being recognised — "
            f"both are indistinguishable from 'those tables have no drift'.")

    def test_no_dead_entries_in_the_header_pin(self):
        """A mapped header that appears nowhere is a stale rule nobody notices."""
        seen = set()
        for doc in mod.DOCS:
            for raw in doc.read_text(encoding="utf-8").splitlines():
                if raw.startswith("|"):
                    key = tuple(c.strip("* ") for c in mod._cells(raw))
                    if key in mod._HEADER_DEFAULT_COL:
                        seen.add(key)
        dead = sorted(set(mod._HEADER_DEFAULT_COL) - seen)
        assert not dead, (
            f"these mapped headers appear in no doc: {dead}. Either the tables "
            f"were renamed (and their rows are now unmapped) or the entries "
            f"are speculative.")


class TestEnvironmentIsScrubbed:

    def test_result_does_not_depend_on_the_ambient_environment(self):
        """Same tree, two environments, one answer.

        ⛔ Measured before the scrub: exporting PROMETHEUS_URL changes the
        captured default of 14 flags across 12 subcommands, so this check would
        go red on a runner that has it set with no doc change at all.
        """
        def run(extra_env):
            env = {**os.environ, **extra_env, "PYTHONIOENCODING": "utf-8"}
            return subprocess.run(
                [sys.executable, "-s", str(SCRIPT), "--json"],
                capture_output=True, timeout=600, env=env, cwd=str(REPO_ROOT))

        clean = run({})
        polluted = run({"PROMETHEUS_URL": "http://sentinel.invalid:9090",
                        "TENANT_API_URL": "http://sentinel.invalid"})
        assert clean.returncode == polluted.returncode
        assert clean.stdout == polluted.stdout, (
            "the verdict changed when unrelated environment variables were "
            "set, so it is a property of the machine rather than of the CLI.")
        assert b"sentinel.invalid" not in polluted.stdout, (
            "an environment value reached the captured defaults; the scrub in "
            "introspect_defaults is not covering it.")


class TestBlindIsNotClean:
    """A check that cannot LOAD the tools must not report that it found nothing.

    ⛔ Counterfactual, measured on this branch before the split: with no command
    loading, ``scan()`` returned 0 findings / ``scored 0`` and ``main()``
    printed "✅ every comparable default matches" at exit 0 — because the
    failures went into ``unscoreable`` and ``main()`` filters exactly that
    prefix out of ``hard_errors``. That is the shape this whole PR is about — a
    gate that is green because nobody is looking — rebuilt inside the gate.

    ⚠️ Not hypothetical: this check's CI leg installs a subset of the 51 tools'
    dependencies, and one of them (``pyyaml``) is not stdlib.
    """

    def test_a_command_that_fails_to_load_is_blind_not_unscoreable(
            self, tmp_path, monkeypatch):
        boom = tmp_path / "boom.py"
        boom.write_text("import a_module_that_does_not_exist\n", encoding="utf-8")
        monkeypatch.setattr(mod, "parse_command_map", lambda: {"boom": "boom.py"})
        monkeypatch.setattr(mod, "_resolve", lambda script: boom)

        captured, unscoreable, blind, faults = mod.introspect_defaults()
        assert captured == {}
        assert not unscoreable, (
            f"a failure to import must NOT land in the soft channel: {unscoreable}")
        assert any("boom" in b and "ModuleNotFoundError" in b for b in blind), blind

    def test_the_soft_channel_still_exists_for_real_repo_facts(
            self, tmp_path, monkeypatch):
        """Control. Without it the assertion above is satisfied by routing
        EVERYTHING to blind, which would red-light the two tools that
        legitimately exit before argparse (guard / parser), with 0."""
        quiet = tmp_path / "quiet.py"
        quiet.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
        monkeypatch.setattr(mod, "parse_command_map", lambda: {"quiet": "quiet.py"})
        monkeypatch.setattr(mod, "_resolve", lambda script: quiet)

        captured, unscoreable, blind, faults = mod.introspect_defaults()
        assert captured == {}
        assert not blind, f"SystemExit is a repo fact, not blindness: {blind}"
        assert any("quiet" in u for u in unscoreable), unscoreable

    @pytest.mark.parametrize("code,door", [("0", "unscoreable"),
                                           ("None", "unscoreable"),
                                           ("2", "blind"), ("1", "blind")])
    def test_an_early_exit_is_routed_as_check_cli_contract_routes_it(
            self, tmp_path, monkeypatch, code, door):
        """#4570: the two lints routed a non-zero SystemExit before argparse
        differently (here unscoreable, there fatal). One capture
        (``capture_argparser``) now answers for both, so the same script lands
        in the same door in each."""
        import check_cli_contract as contract
        early = tmp_path / "early.py"
        early.write_text(f"import sys\nsys.exit({code})\n", encoding="utf-8")
        monkeypatch.setattr(mod, "parse_command_map", lambda: {"early": "early.py"})
        monkeypatch.setattr(mod, "_resolve", lambda script: early)
        monkeypatch.setattr(contract, "parse_command_map",
                            lambda: {"early": "early.py"})
        monkeypatch.setattr(contract, "_resolve", lambda script: early)
        _c, uns, blind, _f = mod.introspect_defaults()
        _c2, uns2, blind2, _f2 = contract.introspect_parsers()
        assert bool(uns) == bool(uns2) == (door == "unscoreable"), (uns, uns2)
        assert bool(blind) == bool(blind2) == (door == "blind"), (blind, blind2)

    def test_an_empty_command_map_is_a_hard_error(self, monkeypatch):
        """`parse_command_map()` returns {} SILENTLY when it cannot find the
        map. Measured before this: every row fell into `no_parser`, and the run
        printed "✅ every comparable default matches" at exit 0."""
        monkeypatch.setattr(mod, "parse_command_map", lambda: {})
        _c, _u, _b, faults = mod.introspect_defaults()
        assert any("zero commands" in f for f in faults), faults

    def test_a_command_that_vanishes_from_the_scan_surface_is_a_hard_error(self):
        """The accounting identity, not a floor.

        ⛔ Measured: one `skip` line in the introspection loop removed 8
        subcommands — 44% of the comparable rows — and a planted drift went
        invisible while every test stayed green, because the only floor
        (`scored >= 100`) sits in pytest with a 47% cushion under a 188-row
        baseline. A count cannot see that; "every command leaves through
        exactly one of the three doors" can.

        ⚠️ The violation cannot be provoked from outside the module — the loop
        always routes each command somewhere — so the invariant is extracted
        and called directly here. That is the honest shape for a tripwire whose
        trigger is a future source edit.
        """
        three = {"a": "a.py", "b": "b.py", "c": "c.py"}
        assert mod._scan_surface_faults(three, {"a": {}}, ["b"], ["c"]) == [], (
            "control: a fully accounted-for run must produce no fault, or the "
            "negative case below proves nothing")
        fault = mod._scan_surface_faults(three, {"a": {}}, ["b"], [])
        assert fault and "accounted for" in fault[0], fault
        assert "3 commands" in fault[0] and "only 2" in fault[0], fault[0]

    def test_the_identity_holds_on_the_real_repo(self):
        """Positive control for the invariant against the actual tree."""
        cmap = mod.parse_command_map()
        captured, unscoreable, blind, faults = mod.introspect_defaults()
        assert cmap, "COMMAND_MAP is empty; every other assertion here is void"
        assert len(captured) + len(unscoreable) + len(blind) == len(cmap)
        assert not faults, faults

    def test_zero_comparable_rows_is_a_hard_error(self, tmp_path):
        """⛔ Measured: deleting every table row from both cli-reference files
        gave rc=0 and "✅ every comparable default matches". The check has no
        other way to notice that its own input vanished."""
        empty = tmp_path / "empty.md"
        empty.write_text("#### widget\n\nno tables here\n", encoding="utf-8")
        _f, stats, notes, _b = mod.scan([empty], _FAKE_DEFAULTS)
        assert stats["scored"] == 0
        assert any("compared nothing" in n for n in notes), notes

    def test_a_planted_drift_reaches_the_process_exit_code(self, monkeypatch):
        """⛔ The one line this entire PR exists for had NO test.

        Measured: rewriting `if findings and args.ci:` to `if findings and
        False:` left all 24 tests green while the check still PRINTED
        `[DRIFT] …` — stdout said drift, the exit code said fine. Every other
        planted-defect test asserts on `scan()`'s return value and never goes
        through `main()`.
        """
        drift = mod.Finding("docs/x.md", 1, "widget", "--rounds", "`5`", "10")
        clean_stats = {"scored": 1, "matched": 0, "doc_prose": 0,
                       "actual_not_literal": 0, "flag_undeclared": 0,
                       "no_parser": 0, "subparser_conflict": 0}
        monkeypatch.setattr(mod, "scan",
                            lambda *a, **k: ([drift], clean_stats, [], {}))
        monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--ci"])
        assert mod.main() != 0, (
            "a drift was found and printed, and the process still exited 0")

        # Control: the same path with no findings must stay 0, otherwise the
        # assertion above is satisfied by a check that always fails.
        monkeypatch.setattr(mod, "scan",
                            lambda *a, **k: ([], clean_stats, [], {}))
        assert mod.main() == 0

    def test_blind_reaches_the_exit_code(self, monkeypatch):
        """The split is only worth anything if it changes the verdict."""
        monkeypatch.setattr(
            mod, "scan",
            lambda *a, **k: ([], {"scored": 0, "matched": 0, "doc_prose": 0,
                                  "actual_not_literal": 0, "flag_undeclared": 0,
                                  "no_parser": 0, "subparser_conflict": 0},
                             ["could not load boom — this check saw NOTHING "
                              "for that command"], {}))
        monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--ci"])
        assert mod.main() != 0, (
            "a run that loaded nothing exited 0; that is indistinguishable "
            "from a run that checked everything and found no drift.")


# #3100: introspection runs each tool as __main__ in THIS process. A tool that
# sets the process crash exit code that way (no tool does since #3393;
# tenant_verify set 1 until then, #3090) must not leave it set: a later tool in the same process (a pytest worker) would
# crash with the wrong code.
_SETS_CRASH_CODE = (
    "import _lib_exitcodes\n"
    "_lib_exitcodes.set_crash_exit_code(1)\n"
    "_lib_exitcodes.set_caller_error_code(1)\n"
    "import argparse\n"
    "argparse.ArgumentParser().parse_args()\n"
)


def test_a_tool_that_sets_the_crash_code_does_not_leave_it_set(tmp_path, monkeypatch):
    tool = tmp_path / "sets_crash.py"
    tool.write_text(_SETS_CRASH_CODE, encoding="utf-8")
    monkeypatch.setattr(mod, "parse_command_map", lambda: {"sets-crash": "sets_crash.py"})
    monkeypatch.setattr(mod, "_resolve", lambda script: tool)
    ec = mod._lib_exitcodes
    # idempotent reset (not save-then-restore): the test starts from the default
    monkeypatch.setattr(ec, "_crash_exit_code", ec.EXIT_CALLER_ERROR)
    monkeypatch.setattr(ec, "_caller_error_code", ec.EXIT_CALLER_ERROR)

    captured, _unscoreable, blind, _faults = mod.introspect_defaults()
    assert "sets-crash" in captured and not blind, (captured, blind)  # the tool ran
    assert ec.get_crash_exit_code() == ec.EXIT_CALLER_ERROR
    assert ec.get_caller_error_code() == ec.EXIT_CALLER_ERROR  # #3124


# ---------------------------------------------------------------------------
# #3139: options declared on a sub-parser (`add_subparsers`) are compared too.
# Before this, only the top-level parser's actions were read, so a command whose
# options all lived on sub-commands (gitops-check repo/local/sidecar, then) had every
# option-table row land in `flag_undeclared` — editing the documented
# `--branch` default from `main` to `master` stayed green.
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def real_defaults():
    captured, _unscoreable, blind, faults = mod.introspect_defaults()
    assert not blind and not faults, (blind, faults)
    return captured


def _mutated_reference(tmp_path: Path, old: str, new: str) -> Path:
    src = REPO_ROOT / "docs" / "cli-reference.md"
    text = src.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"fixture anchor {old!r} is not unique in {src}"
    out = tmp_path / "cli-reference.md"
    out.write_text(text.replace(old, new), encoding="utf-8")
    return out


class TestSubParserDefaults:

    def test_a_sub_command_option_is_introspected(self, real_defaults):
        # config-history: a top-level option plus sub-command ones, side by
        # side (`snapshot -m` and `log --limit` live on sub-parsers).
        assert {"--config-dir", "--message", "--limit"} <= set(
            real_defaults["config-history"])
        assert real_defaults["config-history"]["--message"] == "", (
            "config-history's `snapshot -m` lives on a sub-parser; its default "
            "is not in the introspected map, so its documented default is "
            "never compared.")

    def test_a_wrong_sub_command_default_in_the_real_doc_is_reported(
            self, tmp_path, real_defaults):
        old = "| `-m, --message <TEXT>` | `snapshot`：快照訊息 | （空） |"
        new = "| `-m, --message <TEXT>` | `snapshot`：快照訊息 | `hello` |"
        findings, _stats, _n, _b = mod.scan(
            (_mutated_reference(tmp_path, old, new),), real_defaults)
        assert [(f.command, f.flag) for f in findings] == [("config-history", "-m")], (
            f"changed the documented default of config-history `snapshot -m` and "
            f"the check did not report it: {findings}")

    def test_the_unmutated_copy_is_clean(self, tmp_path, real_defaults):
        """Control for the test above: the copy itself is not what goes red."""
        anchor = "| `-m, --message <TEXT>` | `snapshot`：快照訊息 | （空） |"
        findings, _s, _n, _b = mod.scan(
            (_mutated_reference(tmp_path, anchor, anchor),), real_defaults)
        assert findings == []


def _nested_parser():
    import argparse
    p = argparse.ArgumentParser(prog="widget")
    p.add_argument("--top", default="t")
    sub = p.add_subparsers(dest="action")
    a = sub.add_parser("alpha", aliases=["al"])
    a.add_argument("--same", default=3)
    a.add_argument("--differs", default="x")
    a.add_argument("--only-alpha", default="a")
    b = sub.add_parser("beta")
    b.add_argument("--same", default=3)
    b.add_argument("--differs", default="y")
    inner = b.add_subparsers(dest="inner").add_parser("deep")
    inner.add_argument("--deep-opt", default=7)
    return p


class TestSubParserWalk:

    def test_every_level_is_read(self):
        got = mod._parser_defaults(_nested_parser())
        assert got["--top"] == "t"
        assert got["--only-alpha"] == "a"
        assert got["--same"] == 3
        assert got["--deep-opt"] == 7, "a nested sub-parser was not walked"
        assert "-h" not in got and "--help" not in got

    @pytest.mark.parametrize("cell", ["`x`", "`y`"])
    def test_a_cell_naming_one_of_differing_defaults_is_counted_not_scored(
            self, tmp_path, cell):
        """A flag declared on two sub-commands with different defaults has no
        single answer for a flat options table: a cell naming ONE of them is
        disclosed, never matched as if it were the answer."""
        got = mod._parser_defaults(_nested_parser())
        assert isinstance(got["--differs"], mod.SubParserConflict)
        assert got["--differs"].values == ("x", "y")
        row = f"| `--differs <V>` | d | {cell} |\n"
        findings, stats, _n, _b = mod.scan((_doc(tmp_path, row),), {"widget": got})
        assert findings == [] and stats["scored"] == 0, (cell, findings)
        assert stats["subparser_conflict"] == 1, stats
        # counted once, in its own bucket — not also as a non-literal
        assert stats["actual_not_literal"] == 0 and stats["doc_prose"] == 0, stats

    def test_a_cell_naming_none_of_differing_defaults_is_drift(self, tmp_path):
        """No sub-command defaults to `z`: that is a wrong cell, not an
        ambiguous one (#3139 review F4 — the first revision skipped it)."""
        got = mod._parser_defaults(_nested_parser())
        row = "| `--differs <V>` | d | `z` |\n"
        findings, stats, _n, _b = mod.scan((_doc(tmp_path, row),), {"widget": got})
        assert [f.flag for f in findings] == ["--differs"], (findings, stats)
        assert stats["subparser_conflict"] == 0

    def test_a_wrong_nested_default_is_reported(self, tmp_path):
        row = "| `--deep-opt <N>` | d | `8` |\n"
        findings, _s, _n, _b = mod.scan(
            (_doc(tmp_path, row),), {"widget": mod._parser_defaults(_nested_parser())})
        assert [f.flag for f in findings] == ["--deep-opt"]


class TestSetDefaultsIsTheDefault:
    """argparse applies a parser's `set_defaults(dest=...)` over the action's
    own default (#3139 review F5); the introspected value must be that one."""

    def test_a_sub_parser_override_of_its_own_option(self):
        import argparse
        p = argparse.ArgumentParser()
        s = p.add_subparsers(dest="action").add_parser("run")
        s.add_argument("--fmt", default="text")
        s.set_defaults(fmt="json")
        assert mod._parser_defaults(p)["--fmt"] == "json"
        assert s.parse_args([]).fmt == "json"   # what argparse really does

    def test_a_sub_parser_override_of_an_option_from_parents(self):
        import argparse
        common = argparse.ArgumentParser(add_help=False)
        common.add_argument("--fmt", default="text")
        p = argparse.ArgumentParser()
        sub = p.add_subparsers(dest="action")
        a = sub.add_parser("a", parents=[common])
        a.set_defaults(fmt="json")
        sub.add_parser("b", parents=[common])
        # `parents=` shares the action object and `set_defaults` writes the
        # matching action's default, so argparse gives json on BOTH — the
        # introspected value must follow argparse, not the declaration.
        assert (p.parse_args(["a"]).fmt, p.parse_args(["b"]).fmt) == ("json", "json")
        assert mod._parser_defaults(p)["--fmt"] == "json"

    def test_a_sub_parser_override_of_an_option_declared_above_it(self):
        import argparse
        p = argparse.ArgumentParser()
        p.add_argument("--fmt", default="text")
        sub = p.add_subparsers(dest="action")
        sub.add_parser("a").set_defaults(fmt="json")
        assert p.parse_args(["a"]).fmt == "json"   # what argparse really does
        got = mod._parser_defaults(p)["--fmt"]
        assert isinstance(got, mod.SubParserConflict), got
        assert set(got.values) == {"text", "json"}

    def test_zero_and_false_are_different_defaults(self):
        import argparse
        p = argparse.ArgumentParser()
        sub = p.add_subparsers(dest="action")
        sub.add_parser("a").add_argument("--n", default=0)
        sub.add_parser("b").add_argument("--n", default=False)
        assert isinstance(mod._parser_defaults(p)["--n"], mod.SubParserConflict)


class TestCaptureSandbox:
    """#4570: capturing a parser runs the script's module-level code, and the
    captured parser's `type=` callables run when it parses. Neither may write
    files, start processes or open connections while doing so."""

    def _capture(self, tmp_path, body):
        script = tmp_path / "tool.py"
        script.write_text(body + "import argparse\n"
                          "argparse.ArgumentParser().parse_args()\n", encoding="utf-8")
        return mod.capture_argparser(script)

    @pytest.mark.parametrize("effect", [
        "open({out!r}, 'w').write('x')",
        "open({out!r}, 'a').write('x')",
        "os.close(os.open({out!r}, os.O_CREAT | os.O_WRONLY))",
        "Path({out!r}).touch()",
        "os.mkdir({out!r})",
        "subprocess.run(['touch', {out!r}], check=False)",
        "os.system('touch ' + {out!r})",
        "socket.create_connection(('127.0.0.1', 9), timeout=1)",
    ])
    def test_an_effect_at_module_level_is_refused_and_reported(self, tmp_path, effect):
        out = str(tmp_path / "made")
        parser, why, crash = self._capture(
            tmp_path, "import os, socket, subprocess\nfrom pathlib import Path\n"
            + effect.format(out=out) + "\n")
        assert parser is None and why is None, (why, crash)
        assert "SandboxRefusal" in crash and "refused while capturing" in crash, crash
        assert not os.path.exists(out), f"{effect}: the effect was made"

    def test_a_script_that_copes_with_a_refusal_still_yields_its_parser(self, tmp_path):
        """A ``PermissionError``: the script's own `except OSError` carries
        on, with the effect not made."""
        out = tmp_path / "made"
        parser, why, crash = self._capture(
            tmp_path, f"try:\n    open({str(out)!r}, 'w')\nexcept OSError:\n    pass\n")
        assert parser is not None and why is None and crash is None, (why, crash)
        assert not out.exists()

    def test_reading_and_a_read_only_git_are_allowed(self, tmp_path):
        """What real tools do before argparse: read files, and
        `require_git_project_root`'s `git -C <dir> rev-parse` (#2852)."""
        parser, why, crash = self._capture(tmp_path, (
            "import subprocess\n"
            f"open({str(SCRIPT)!r}, encoding='utf-8').read()\n"
            f"subprocess.run(['git', '-C', {str(mod.REPO_ROOT)!r}, 'rev-parse',"
            " '--show-toplevel'], capture_output=True, check=True)\n"))
        assert parser is not None, (why, crash)

    @pytest.mark.parametrize("argv", [
        ["git", "status"], ["git", "-c", "core.fsmonitor=true", "rev-parse"],
        ["sh", "-c", "git rev-parse"]])
    def test_any_other_git_or_a_git_inside_a_shell_is_refused(self, tmp_path, argv):
        _p, _w, crash = self._capture(
            tmp_path, f"import subprocess\nsubprocess.run({argv!r}, capture_output=True)\n")
        assert crash and "subprocess.Popen" in crash, crash

    @pytest.mark.parametrize("before", [False, True])
    def test_outside_a_capture_nothing_is_refused(self, tmp_path, monkeypatch, before):
        """The hook stays installed (audit hooks cannot be removed); it is
        gated, and bytecode writing is given back."""
        monkeypatch.setattr(sys, "dont_write_bytecode", before)
        self._capture(tmp_path, "")
        (tmp_path / "after.txt").write_text("x", encoding="utf-8")
        assert subprocess.run([sys.executable, "-c", "pass"], check=False, timeout=60).returncode == 0
        assert sys.dont_write_bytecode == before

    def test_the_parse_may_write_only_below_its_scratch_cwd(self, tmp_path):
        """``check_cli_contract._parse_outcome``: `FileType('w')` with a
        relative path writes into the scratch cwd, as argparse would; a
        `type=` callable that writes elsewhere or starts a process fails the
        parse as a crash."""
        import argparse
        import check_cli_contract as contract
        out = tmp_path / "made"
        p = argparse.ArgumentParser()
        p.add_argument("--o", type=argparse.FileType("w"))
        p.add_argument("--w", type=lambda v: open(str(out), "w", encoding="utf-8"))
        p.add_argument("--x", type=lambda v: subprocess.run(["true"], check=False, timeout=60))
        assert contract._parse_outcome(p, ["--o", "rel.txt"])[0] == "ok"
        kind, text = contract._parse_outcome(p, ["--w", "1"])
        assert kind == "crash" and "refused while capturing" in text, text
        assert not out.exists()
        kind, text = contract._parse_outcome(p, ["--x", "1"])
        assert kind == "crash" and "subprocess.Popen" in text, text

    @pytest.mark.parametrize("executable,argv,allowed", [
        (None, ["git", "-C", "/r", "rev-parse", "--show-toplevel"], True),
        # Windows: Popen joins the list before auditing it (list2cmdline).
        (None, 'git -C "C:/a repo" rev-parse --show-toplevel', True),
        (None, "git.exe rev-parse", True),
        (None, 'git -C "C:/a repo" status', False),
        # what runs is `executable`, whatever argv[0] says
        ("/usr/bin/touch", ["git", "rev-parse"], False),
        ("/usr/bin/git", ["git", "rev-parse"], True),
    ])
    def test_the_git_exemption_reads_what_actually_runs(self, executable, argv, allowed):
        assert mod._read_only_git(executable, argv) is allowed

    def test_an_executable_beside_a_git_argv_is_refused(self, tmp_path):
        out = tmp_path / "rev-parse"
        _p, _w, crash = self._capture(tmp_path, (
            "import subprocess\n"
            f"subprocess.run(['git', 'rev-parse'], executable='touch', cwd={str(tmp_path)!r})\n"))
        assert crash and "subprocess.Popen" in crash, crash
        assert not out.exists()

    def test_the_parse_may_change_files_below_its_scratch_cwd_only(self, tmp_path):
        """Not only `open`: mkdir / rename / remove below the scratch cwd are
        the parse's own; anywhere else they are refused."""
        import argparse
        import check_cli_contract as contract
        p = argparse.ArgumentParser()
        p.add_argument("--d", type=lambda v: os.makedirs(v))
        assert contract._parse_outcome(p, ["--d", "out/sub"])[0] == "ok"
        kind, text = contract._parse_outcome(p, ["--d", str(tmp_path / "made")])
        assert kind == "crash" and "os.mkdir" in text, text
        assert not (tmp_path / "made").exists()

    def test_a_module_level_chdir_or_variable_does_not_outlive_the_capture(
            self, tmp_path, monkeypatch):
        monkeypatch.delenv("DA_REVIEW_PROBE", raising=False)
        cwd = os.getcwd()
        parser, why, crash = self._capture(tmp_path, (
            "import os\n"
            f"os.chdir({str(tmp_path)!r})\n"
            "os.environ['DA_REVIEW_PROBE'] = 'x'\n"))
        assert parser is not None, (why, crash)
        assert os.getcwd() == cwd
        assert "DA_REVIEW_PROBE" not in os.environ
