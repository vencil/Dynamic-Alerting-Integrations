"""scripts/tools/_lib_makefile.py — the one reader of the Makefile (#5021 PR-6a).

What is pinned: the files are make's answer (an `include`, also through a
variable, is followed in make's reading order), the text and the lines are
those files' and point at the right file and line, no recipe runs while the
database is read, the database parses into rules / recipes / variables, and
every way of not getting an answer (no make, no Makefile, a Makefile make
refuses) is an error, never an empty answer.
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

import pytest
import yaml

import _lib_makefile as lm

REPO = Path(__file__).resolve().parents[2]

needs_make = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("make") is None,
    reason="needs GNU make to answer for its own rule database")


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


_SPLIT = {
    "Makefile": "MK_DIR := make\n.PHONY: top\ntop: a b | c\n\t@echo top\n"
                "include $(MK_DIR)/one.mk\n-include make/missing.mk\ninclude make/two.mk\n",
    "make/one.mk": ".PHONY: a\na:\n\t@python3 scripts/a.py\n",
    "make/two.mk": "b: ; @echo b\nNAME = $(MK_DIR)/x\ndefine BLOCK\nl1\nl2\nendef",
}


@needs_make
def test_the_files_are_makes_answer_in_reading_order(tmp_path: Path) -> None:
    root = _tree(tmp_path, _SPLIT)
    assert [p.relative_to(root).as_posix() for p in lm.sources(root)] == [
        "Makefile", "make/one.mk", "make/two.mk"]


@needs_make
def test_text_and_lines_are_the_files_one_after_another(tmp_path: Path) -> None:
    root = _tree(tmp_path, _SPLIT)
    text = lm.text(root)
    # two.mk has no final newline: the join adds none after the last file
    assert text == _SPLIT["Makefile"] + _SPLIT["make/one.mk"] + _SPLIT["make/two.mk"]
    lines = list(lm.lines(root))
    assert [ln.text for ln in lines] == text.splitlines()
    a = next(ln for ln in lines if ln.text.startswith("a:"))
    assert (a.path, a.lineno) == ("make/one.mk", 2)


@needs_make
def test_a_file_without_a_final_newline_does_not_glue_onto_the_next(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"Makefile": "include x.mk\nlast: ; @true", "x.mk": "x: ; @true"})
    assert lm.text(root).splitlines() == ["include x.mk", "last: ; @true", "x: ; @true"]


@needs_make
def test_the_repo_text_is_every_file_make_reads() -> None:
    """Equivalence for every migrated reader: the text is the root Makefile and
    each make/*.mk it includes (#5021 PR-6b), byte for byte, in make's order."""
    sources = lm.sources(REPO)
    assert len(sources) > 1 and sources[0] == REPO / lm.MAKEFILE, sources
    parts = [p.read_text(encoding="utf-8") for p in sources]
    assert all(t.endswith("\n") for t in parts)
    assert lm.text(REPO) == "".join(parts)


@needs_make
def test_the_database_parses(tmp_path: Path) -> None:
    db = lm.database(_tree(tmp_path, _SPLIT))
    top = db.rules["top"]
    assert (top.prerequisites, top.order_only, top.recipe, top.phony) == (
        ("a", "b"), ("c",), ("@echo top",), True)
    assert top.recipe_from == ("Makefile", 4)
    assert db.rules["a"].recipe_from == ("make/one.mk", 3)
    assert db.recipes()["a"] == ["@python3 scripts/a.py"]
    assert db.rules["b"].phony is False
    assert "__lib_makefile_database__" not in db.rules
    v = db.variables
    assert (v["MK_DIR"].value, v["MK_DIR"].flavor, v["MK_DIR"].source) == ("make", "simple", ("Makefile", 1))
    assert (v["NAME"].value, v["NAME"].flavor) == ("$(MK_DIR)/x", "recursive")
    assert v["BLOCK"].value == "l1\nl2"


@needs_make
def test_reading_runs_no_recipe(tmp_path: Path, monkeypatch) -> None:
    """Not the default goal, not a `+` line, not a `$(MAKE)` line, and not
    under a parent make's `MAKEFLAGS`."""
    root = _tree(tmp_path, {"Makefile": (
        "all: side\n\ttouch ran-all\nside:\n\t+touch ran-plus\n\t$(MAKE) -v > ran-make\n")})
    monkeypatch.setenv("MAKEFLAGS", "-n")
    monkeypatch.setenv("MAKEFILES", str(root / "nope.mk"))
    db = lm.database(root)
    assert set(db.rules) >= {"all", "side"}
    assert sorted(p.name for p in root.iterdir()) == ["Makefile"]
    assert db.makefile_list == ("Makefile",)


@needs_make
def test_the_repo_database_matches_what_the_readers_read_before() -> None:
    """Anti-vacuity over the real tree: rules, recipes and variables are there."""
    db = lm.database(REPO)
    assert {"help", "pr-preflight", "trivy-scan-all"} <= set(db.rules)
    assert db.rules["trivy-scan-all"].phony and db.rules["trivy-scan-all"].prerequisites
    assert db.variables["PYTHONUTF8"].value == "1"
    assert db.variables["MAKEFILE_LIST"].value.split()[0] == "Makefile"


@needs_make
def test_a_rewritten_makefile_is_read_again(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"Makefile": "one: ; @true\n"})
    assert "one" in lm.rules(root)
    (root / "Makefile").write_text("two: ; @true\n", encoding="utf-8")
    assert "two" in lm.rules(root) and "one" not in lm.rules(root)
    # and an included file counts as part of the answer
    _tree(root, {"Makefile": "include x.mk\n", "x.mk": "x1: ; @true\n"})
    assert "x1" in lm.rules(root)
    (root / "x.mk").write_text("x2: ; @true\n", encoding="utf-8")
    assert "x2" in lm.rules(root)


def test_no_makefile_is_an_error_unless_the_caller_says_it_is_fine(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        lm.sources(tmp_path)
    with pytest.raises(FileNotFoundError):
        lm.text(tmp_path)
    assert lm.sources(tmp_path, missing_ok=True) == []
    assert lm.text(tmp_path, missing_ok=True) == ""
    assert list(lm.lines(tmp_path, missing_ok=True)) == []
    with pytest.raises(lm.MakefileReadError, match="no Makefile"):
        lm.database(tmp_path)


def test_no_make_is_an_error_not_an_empty_answer(tmp_path: Path, monkeypatch) -> None:
    root = _tree(tmp_path, {"Makefile": "x: ; @true\n"})
    monkeypatch.setattr(lm.shutil, "which", lambda name: None)
    lm.clear_cache()
    with pytest.raises(lm.MakeUnavailable, match="not on PATH"):
        lm.text(root)
    with pytest.raises(lm.MakeUnavailable):
        lm.recipes(root)


@needs_make
def test_a_makefile_make_refuses_is_an_error(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"Makefile": "\t@echo a recipe before any target\n"})
    with pytest.raises(lm.MakefileReadError, match="recipe commences before first target"):
        lm.text(root)


def test_the_recipe_parse_on_a_database_text() -> None:
    """The pure parse, on text shaped as make prints it: the TAB lines of a
    block are its recipe, a rule line names one or more targets, and a
    `:=` line is not a rule."""
    db = "\n".join([
        "# Variables", "A := 1", "", "# Files",
        "x y: z", "#  recipe to execute (from 'Makefile', line 3):", "\t@echo $(A)",
        "\tpython3 scripts/a.py", "",
        "B := 2", "", "z:", ""])
    assert lm.parse_recipes(db) == {"x": ["@echo $(A)", "python3 scripts/a.py"],
                                    "y": ["@echo $(A)", "python3 scripts/a.py"], "z": []}


def test_a_database_without_its_sections_is_an_error() -> None:
    with pytest.raises(lm.MakefileReadError, match="# Files"):
        lm.parse_rules("# Variables\nA := 1\n")
    with pytest.raises(lm.MakefileReadError, match="# Variables"):
        lm.parse_variables("# Files\n")
    with pytest.raises(lm.MakefileReadError, match="MAKEFILE_LIST"):
        lm.parse_database("# Variables\nA := 1\n\n# Files\n", Path("."))


# --- what make prints that is not a plain rule (#5066 review) -----------------

_SHAPES = {"Makefile": (
    "override OV := ov\n"
    "define ML :=\nline1\nline2 = ghost\nendef\n"
    "ts: VAR := tsv\nts: private PV = 2\nts: override OC += 3\nts:\n\t@echo $(VAR)\n"
    "cont:\n\t@echo a \\\n   b \\\n\tc\n\t@echo d\n"
    "dc:: p1\n\t@echo one\ndc:: p2\n\t@echo two\n"
    "p1 p2: ; @true\n")}


@needs_make
def test_a_target_specific_variable_is_not_a_rule_line(tmp_path: Path) -> None:
    """`ts: VAR := tsv` is printed in the block of `ts`, before its rule line."""
    ts = lm.rules(_tree(tmp_path, _SHAPES))["ts"]
    assert (ts.prerequisites, ts.recipe, ts.recipe_from) == ((), ("@echo $(VAR)",), ("Makefile", 10))


@needs_make
def test_a_continued_recipe_line_indented_with_spaces_is_kept(tmp_path: Path) -> None:
    assert lm.rules(_tree(tmp_path, _SHAPES))["cont"].recipe == (
        "@echo a \\", "   b \\", "c", "@echo d")


@needs_make
def test_every_double_colon_rule_of_a_target_is_kept(tmp_path: Path) -> None:
    dc = lm.rules(_tree(tmp_path, _SHAPES))["dc"]
    assert (dc.prerequisites, dc.recipe, dc.recipe_from) == (
        ("p1", "p2"), ("@echo one", "@echo two"), ("Makefile", 17))


@needs_make
def test_override_and_multi_line_simple_variables(tmp_path: Path) -> None:
    v = lm.variables(_tree(tmp_path, _SHAPES))
    assert (v["OV"].value, v["OV"].origin, v["OV"].source) == (
        "ov", "'override' directive", ("Makefile", 1))
    assert (v["ML"].value, v["ML"].flavor, v["ML"].source) == (
        "line1\nline2 = ghost", "simple", ("Makefile", 2))
    assert "line2" not in v


# --- nothing of the tree's runs while it is read (#5066 review F2) ------------

@needs_make
@pytest.mark.parametrize("rule", ["%:: ; +touch PWNED_$@", "%: ; +touch PWNED_$@"])
def test_a_match_anything_rule_does_not_run_while_reading(tmp_path: Path, rule: str) -> None:
    """The goal has a recipe of its own, so make looks for no rule to make it."""
    root = _tree(tmp_path, {"Makefile": "x:\n\t@true\n" + rule + "\n"})
    lm.database(root)
    assert sorted(p.name for p in root.iterdir()) == ["Makefile"]
    assert lm.unsafe_rules(root) == ["% (Makefile:3): a match-anything rule with a recipe"]


@needs_make
def test_a_rule_that_remakes_a_makefile_is_reported(tmp_path: Path) -> None:
    """make remakes an included makefile that has a rule, whatever the goal:
    no flag stops it, so the tree must not have one."""
    root = _tree(tmp_path, {
        "Makefile": "-include gen.mk\ngen.mk: ; @echo 'y: ; @true' > gen.mk\n"
                    "include make/x.mk\nx: ; @true\n",
        "make/x.mk": "%.mk: ; @true\n"})
    found = lm.unsafe_rules(root)
    assert found == ["%.mk (make/x.mk:1): remakes gen.mk, make/x.mk, read by make",
                     "gen.mk (Makefile:2): remakes gen.mk, read by make"]


@needs_make
def test_a_default_rule_is_reported(tmp_path: Path) -> None:
    root = _tree(tmp_path, {"Makefile": "x: ; @true\n.DEFAULT: ; @echo made $@\n"})
    assert lm.unsafe_rules(root) == [
        ".DEFAULT (Makefile:2): runs for a missing -include'd makefile"]


@needs_make
def test_the_repo_has_no_rule_that_runs_while_it_is_read() -> None:
    assert lm.unsafe_rules(REPO) == []


# --- the hooks that read the Makefile run when what they read changes --------

_IMPORTS_LIB = re.compile(r"^(?:import|from) _lib_makefile\b", re.MULTILINE)


def _hooks_missing_the_split(config: str) -> "tuple[list[str], list[str]]":
    """Hooks whose script reads the Makefile through the library and whose
    `files:` takes the root Makefile but not an included `make/*.mk` or the
    library itself: a change there would not run them. Derived from the
    scripts, not a list of hook ids. (hooks judged, hooks that miss)"""
    judged, out = [], []
    for repo in yaml.safe_load(config)["repos"]:
        for hook in repo.get("hooks", []):
            words = " ".join([hook.get("entry", ""), *(hook.get("args") or [])])
            readers = [s for s in re.findall(r"scripts/[\w/]+\.py", words)
                       if (REPO / s).is_file()
                       and _IMPORTS_LIB.search((REPO / s).read_text(encoding="utf-8"))]
            files = hook.get("files")
            if not readers or files is None or not re.search(files, "Makefile"):
                continue
            judged.append(hook["id"])
            missed = [p for p in ("make/x.mk", "scripts/tools/_lib_makefile.py")
                      if not re.search(files, p)]
            if missed:
                out.append(f"{hook['id']}: {', '.join(missed)}")
    return judged, out


def test_every_hook_that_reads_the_makefile_runs_when_an_included_file_changes() -> None:
    config = (REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    judged, missing = _hooks_missing_the_split(config)
    assert {"makefile-targets-check", "chart-ship-surface", "unpinned-deps-check"} <= set(judged)
    assert missing == []
