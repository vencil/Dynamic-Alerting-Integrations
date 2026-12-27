#!/usr/bin/env python3
"""test_lib_toolcount.py — the single definition of "what is a Python tool".

The generator that writes docs/internal/tool-map.md and the lint that
requires every tool to be listed there share it (#1511). #1541 set the
boundary at `_`: every `_`-prefixed module is a helper, not a tool.

Every assertion that touches a filesystem runs against a SYNTHETIC tree,
not the repo's own: `_build_tree` holds one of every shape the predicate
has to judge, including the ones the repo tree happens not to have.

⚠️ `TestThePredicate` is the exception and says so: it feeds bare
`Path("name.py")` strings and touches no tree at all, so it pins the
predicate's answer for a filename — never that any such file exists here.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = REPO_ROOT / "scripts" / "tools"
for _p in (str(_TOOLS), str(_TOOLS / "lint"), str(_TOOLS / "dx")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _lib_toolcount as tc  # noqa: E402

_STUB = ('#!/usr/bin/env python3\n'
         '"""stub.py — a stub tool."""\n\n\n'
         'def main():\n'
         '    return 0\n')

# Every shape the predicate has to judge, and why it is here.
_TREE = (
    "ops/alpha.py",           # tool
    "ops/beta.py",            # tool
    "dx/gamma.py",            # tool
    "dx/__init__.py",         # skipped: package marker
    "dx/custom/__init__.py",  # nested package — a flat glob cannot see it
    "dx/custom/loader.py",    # library inside that package
    "lint/delta.py",          # tool
    "lint/_lib_helper.py",    # skipped: shared library
    "ops/_grar_part.py",      # skipped: helper without `_lib` (#1541)
    "validate_all.py",        # repo-root tool: tool-map scope only
    "_lib_shared.py",         # skipped at the root too
)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _build_tree(root: Path) -> Path:
    """Write `_TREE` under `root/scripts/tools` and return that directory."""
    tools = root / "scripts" / "tools"
    for rel in _TREE:
        path = tools / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_STUB, encoding="utf-8", newline="\n")
    (tools / "notes.txt").write_text("not python\n",
                                     encoding="utf-8", newline="\n")
    return tools


def _names(entries):
    return sorted(path.name for _subdir, path in entries)


class TestThePredicate:
    def test_it_judges_both_directions(self):
        """A predicate tested only on tools drifts into "accept anything"."""
        for name in ("alpha.py", "validate_all.py", "check_x.py"):
            assert tc.is_tool_file(Path(name)), (
                "%s must be judged a tool; the predicate has drifted "
                "towards rejecting everything" % name)
        for name in ("_lib_io.py", "__init__.py", "notes.txt", "README.md"):
            assert not tc.is_tool_file(Path(name)), (
                "%s must NOT be judged a tool; the predicate has drifted "
                "towards accepting everything" % name)

    def test_underscore_helpers_are_not_tools(self):
        """#1541: the boundary is `_`, not `_lib`. `verify_diff_rules.yaml`
        already calls these 「子目錄共用 helper」; this
        predicate agrees."""
        for name in ("_grar_parse.py", "_registry_lib.py",
                     "_version_patterns.py"):
            assert not tc.is_tool_file(Path(name)), name
            assert tc.is_helper_file(Path(name)), name
        assert not tc.is_helper_file(Path("__init__.py"))

    def test_the_suffix_is_case_insensitive(self):
        """#1541: Windows' glob hands back `B.PY`; it must be judged the
        same on every platform."""
        assert tc.is_tool_file(Path("B.PY"))
        assert tc.is_helper_file(Path("_h.Py"))


class TestTheScope:
    def test_it_lists_the_subdirectories_and_the_root(self, tmp_path):
        """The helpers and the nested package in `_TREE` must stay out:
        `rglob` or an inert `HELPER_PREFIX` would both show up here."""
        tools = _build_tree(tmp_path)

        assert _names(tc.tool_map_scope(tools)) == [
            "alpha.py", "beta.py", "delta.py", "gamma.py", "validate_all.py"]

    def test_root_entries_are_tagged_so_a_caller_can_tell_them_apart(
            self, tmp_path):
        tools = _build_tree(tmp_path)

        tagged = {path.name: subdir for subdir, path
                  in tc.tool_map_scope(tools)}
        assert tagged["validate_all.py"] is None
        assert tagged["alpha.py"] == "ops"
        assert tagged["delta.py"] == "lint"

    def test_a_missing_subdirectory_is_skipped(self, tmp_path):
        tools = tmp_path / "scripts" / "tools"
        (tools / "ops").mkdir(parents=True)
        (tools / "ops" / "only.py").write_text(_STUB, encoding="utf-8",
                                               newline="\n")
        assert _names(tc.tool_map_scope(tools)) == ["only.py"]

    def test_a_repeated_subdirectory_is_listed_once(
            self, tmp_path, monkeypatch):
        tools = _build_tree(tmp_path)
        before = tc.tool_map_scope(tools)
        monkeypatch.setattr(tc, "COUNT_SUBDIRS", tc.COUNT_SUBDIRS + ("ops",))
        assert tc.tool_map_scope(tools) == before


class TestBothConsumers:
    """The tool map's writer and its coverage check read one definition."""

    def _consumers(self, tmp_path, monkeypatch):
        tools = _build_tree(tmp_path)
        checker = _load("vdv_toolcount",
                        _TOOLS / "lint" / "validate_docs_versions.py")
        generator = _load("gtm_toolcount",
                          _TOOLS / "dx" / "generate_tool_map.py")
        monkeypatch.setattr(checker, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(generator, "TOOLS_ROOT", tools)
        return checker, generator

    def test_a_new_counted_subdirectory_must_be_categorised_not_guessed(
            self, tmp_path, monkeypatch):
        """⛔ The tool map is a shipped document; a guess belongs to nobody.

        `gather_tools` follows `COUNT_SUBDIRS` since #1511, which made
        `get_tool_category`'s old `.get(subdir, "dx")` fallback reachable.
        Measured before it was closed: a fourth declared subdirectory's
        tools were filed under `dx` and written into tool-map.md with
        nothing said. Declaring a subdirectory and categorising it are now
        one edit, not one edit and a silent default.
        """
        _checker, generator = self._consumers(tmp_path, monkeypatch)
        extra = tmp_path / "scripts" / "tools" / "zzscope"
        extra.mkdir()
        (extra / "cut_release.py").write_text(_STUB, encoding="utf-8",
                                              newline="\n")
        monkeypatch.setattr(tc, "COUNT_SUBDIRS",
                            tc.COUNT_SUBDIRS + ("zzscope",))

        with pytest.raises(KeyError, match="zzscope"):
            generator.gather_tools()

    def test_the_generator_lists_the_scope(self, tmp_path, monkeypatch):
        _checker, generator = self._consumers(tmp_path, monkeypatch)

        categorized = generator.gather_tools()
        listed = sorted(name for rows in categorized.values()
                        for name, _desc in rows)
        assert listed == ["alpha.py", "beta.py", "delta.py", "gamma.py",
                          "validate_all.py"]
        assert "validate_all.py" in [n for n, _d in categorized["ops"]]

    def test_a_map_of_the_scope_satisfies_the_coverage_check(
            self, tmp_path, monkeypatch):
        """Both directions: a map missing the root tool is reported, a map
        of the whole scope is silent."""
        checker, _generator = self._consumers(tmp_path, monkeypatch)
        internal = tmp_path / "docs" / "internal"
        internal.mkdir(parents=True)
        monkeypatch.setattr(checker, "DOCS_DIR", tmp_path / "docs")
        tool_map = internal / "tool-map.md"
        scope = tc.tool_map_scope(tmp_path / "scripts" / "tools")

        def _write_map(entries):
            tool_map.write_text(
                "".join("- `%s`\n" % path.name for _subdir, path in entries),
                encoding="utf-8", newline="\n")

        _write_map([e for e in scope if e[0] is not None])
        assert [i.message for i in checker.check_tool_map_coverage()] == [
            "tool not listed in tool-map: validate_all.py"]

        _write_map(scope)
        assert checker.check_tool_map_coverage() == []


class TestPlatformIndependence:
    """#1541: the same tree must give the same answer on Linux and Windows."""

    def test_directory_and_suffix_case_do_not_change_the_count(self, tmp_path):
        tools = tmp_path / "tools"
        (tools / "OPS").mkdir(parents=True)
        (tools / "OPS" / "Tool.PY").write_text(_STUB, encoding="utf-8")
        (tools / "OPS" / "_helper.py").write_text(_STUB, encoding="utf-8")
        assert tc.tool_map_scope(tools) == [
            ("ops", tools / "OPS" / "Tool.PY")]
        assert [p.name for _s, p in tc.helper_scope(tools)] == ["_helper.py"]


class TestAMissingRoot:
    def test_both_halves_of_the_partition_report_nothing(self, tmp_path):
        """`iterdir` on a missing directory raises; both scopes must return
        an empty list instead, the way the old `glob` did."""
        missing = tmp_path / "no-such-tools"
        assert tc.tool_map_scope(missing) == []
        assert tc.helper_scope(missing) == []


class TestThePartitionIsComplete:
    def test_every_py_in_scope_is_a_tool_or_a_helper_never_both(self, tmp_path):
        """`generate_tool_map` lists tools in tables and helpers in a
        footer; a file in neither would vanish from the map."""
        tools = _build_tree(tmp_path)
        tools_ = {p for _s, p in tc.tool_map_scope(tools)}
        helpers = {p for _s, p in tc.helper_scope(tools)}
        assert not tools_ & helpers
        flat = [p for d in [tools] + [tools / s for s in tc.COUNT_SUBDIRS]
                if d.is_dir() for p in d.glob("*.py")
                if not p.name.startswith("__")]
        assert set(flat) == tools_ | helpers, sorted(
            p.name for p in set(flat) - tools_ - helpers)
