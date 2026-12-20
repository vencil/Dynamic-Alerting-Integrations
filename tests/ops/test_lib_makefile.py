"""scripts/tools/_lib_makefile.py — the one reader of the Makefile (#5021 PR-6a).

What is pinned: the files are make's answer (an `include`, also through a
variable, is followed in make's reading order), the text and the lines are
those files' and point at the right file and line, no recipe runs while the
database is read, the database parses into rules / recipes / variables, and
every way of not getting an answer (no make, no Makefile, a Makefile make
refuses) is an error, never an empty answer.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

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


def test_the_repo_text_is_the_makefile_while_it_is_one_file() -> None:
    """Equivalence for every migrated reader: with no `include`, the text is
    byte for byte what reading the root Makefile gave."""
    if len(lm.sources(REPO)) != 1:
        pytest.skip("the Makefile includes other files: the text is theirs too")
    assert lm.text(REPO) == (REPO / "Makefile").read_text(encoding="utf-8")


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
    assert {"help", "pr-preflight", "pre-tag"} <= set(db.rules)
    assert db.rules["pre-tag"].phony and db.rules["pre-tag"].prerequisites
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
