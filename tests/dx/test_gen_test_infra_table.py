"""gen_test_infra_table.py: test-map's helper table is derived from the helpers' docstrings (#4966)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import gen_test_infra_table as gen

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "tools" / "dx" / "gen_test_infra_table.py"


def _tree(tmp_path: Path, helpers: "dict[str, str]", page: str) -> Path:
    for rel, text in helpers.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    (tmp_path / gen.DOC_REL).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / gen.DOC_REL).write_text(page, encoding="utf-8")
    return tmp_path


_PAGE = f"# t\n\nhand text\n\n{gen.BEGIN}\nold\n{gen.END}\n\nmore hand text\n"


def test_the_committed_table_is_in_sync():
    """The pre-commit hook's check, in CI: the committed page equals what the
    generator writes from the helpers on disk."""
    page = (REPO / gen.DOC_REL).read_text(encoding="utf-8")
    assert gen.splice(page, gen.render(REPO)) == page, (
        "docs/internal/test-map.md's helper table is stale; run `make test-infra-table`")


def test_every_helper_is_a_row_and_nothing_else_is(tmp_path):
    root = _tree(tmp_path, {
        "tests/_a.py": '"""Alpha helper.\n\nMore detail."""\n',
        "tests/shared/_b.py": '"""Beta | piped."""\n',
        "tests/test_c.py": '"""Not a helper."""\n',
        "tests/shared/deep/_d.py": '"""Not directly under a helper dir."""\n',
    }, _PAGE)
    table = gen.render(root)
    assert "| `tests/_a.py` | Alpha helper. |" in table
    assert "| `tests/shared/_b.py` | Beta \\| piped. |" in table
    assert "test_c.py" not in table and "_d.py" not in table


def test_a_long_first_paragraph_is_cut_at_its_first_sentence():
    long = "First sentence here. " + "x" * 200
    assert gen.summary(f'"""{long}"""\n', "m.py") == "First sentence here."
    assert gen.summary('"""Runner for two modules: ' + "y" * 200 + '"""\n', "m.py") == \
        "Runner for two modules"


@pytest.mark.parametrize("source", ["x = 1\n", '""""""\n', "def (:\n"])
def test_a_helper_without_a_usable_docstring_is_refused(source):
    with pytest.raises(ValueError):
        gen.summary(source, "m.py")


def test_only_the_text_between_the_markers_changes(tmp_path):
    root = _tree(tmp_path, {"tests/_a.py": '"""Alpha."""\n'}, _PAGE)
    new = gen.splice(_PAGE, gen.render(root))
    assert new.startswith("# t\n\nhand text\n\n") and new.endswith("\n\nmore hand text\n")
    assert "old" not in new


@pytest.mark.parametrize("page", ["no markers\n", f"{gen.BEGIN}\n{gen.END}\n{gen.BEGIN}\n"])
def test_missing_or_repeated_markers_are_refused(page):
    with pytest.raises(ValueError):
        gen.splice(page, "x")


def test_check_and_write_through_the_cli(tmp_path):
    root = _tree(tmp_path, {"tests/_a.py": '"""Alpha."""\n'}, _PAGE)
    # The tool works on the tree whose scripts/tools it sits in, not the cwd:
    # run a copy inside tmp, with the libraries it imports.
    copy = root / "scripts" / "tools" / "dx"
    copy.mkdir(parents=True)
    (copy / SCRIPT.name).write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    for lib in (REPO / "scripts" / "tools").glob("_lib_*.py"):
        (root / "scripts" / "tools" / lib.name).write_text(lib.read_text(encoding="utf-8"),
                                                            encoding="utf-8")
    script = copy / "gen_test_infra_table.py"

    def run_copy(*args):
        return subprocess.run([sys.executable, str(script), *args], cwd=root,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    r = run_copy("--check")
    assert r.returncode == 1 and "DRIFT" in r.stderr, (r.returncode, r.stderr)
    r = run_copy()
    assert r.returncode == 0 and "WROTE" in r.stdout, (r.returncode, r.stdout, r.stderr)
    r = run_copy("--check")
    assert r.returncode == 0, (r.returncode, r.stderr)
    (root / "tests" / "_bad.py").write_text("x = 1\n", encoding="utf-8")
    r = run_copy("--check")
    assert r.returncode == 2 and "no module docstring" in r.stderr, (r.returncode, r.stderr)
