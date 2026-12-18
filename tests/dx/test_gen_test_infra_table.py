"""gen_test_infra_table.py: test-map's helper table is derived from the helpers' docstrings (#4966)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import gen_test_infra_table as gen

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "tools" / "dx" / "gen_test_infra_table.py"


#: git with nothing of the caller's pointing it elsewhere (pytest may itself
#: run under a git hook that exports GIT_DIR / GIT_INDEX_FILE).
_GIT_ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, env=_GIT_ENV, check=True,
                   capture_output=True, timeout=60)


def _write(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def _tree(tmp_path: Path, helpers: "dict[str, str]", page: str) -> Path:
    """A git work tree whose index holds *helpers* and the page: the helpers
    are listed by `git ls-files`, so a file only on disk is not one."""
    for rel, text in helpers.items():
        _write(tmp_path, rel, text)
    _write(tmp_path, gen.DOC_REL, page)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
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


def test_an_untracked_helper_is_not_a_row(tmp_path):
    """A scratch `tests/_x.py` that was never added is not read — even one
    without a docstring, which would otherwise make the check rc 2."""
    root = _tree(tmp_path, {"tests/_a.py": '"""Alpha."""\n'}, _PAGE)
    _write(root, "tests/_scratch.py", "x = 1\n")
    assert "_scratch.py" not in gen.render(root)
    _git(root, "add", "tests/_scratch.py")
    with pytest.raises(ValueError, match="no module docstring"):
        gen.render(root)


def test_a_tracked_helper_deleted_on_disk_is_not_a_row(tmp_path):
    root = _tree(tmp_path, {"tests/_a.py": '"""Alpha."""\n',
                            "tests/_gone.py": '"""Gone."""\n'}, _PAGE)
    (root / "tests" / "_gone.py").unlink()
    assert "_gone.py" not in gen.render(root)


def test_a_tree_git_cannot_list_is_refused(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    _write(tmp_path, "tests/_a.py", '"""Alpha."""\n')
    with pytest.raises(ValueError, match="git ls-files failed"):
        gen.helper_files(tmp_path)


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
    # The tool works on the tree whose scripts/tools it sits in, not the cwd:
    # run a copy inside tmp, with the libraries it imports, in a git work tree
    # of its own (the tool refuses any other, #2852).
    copy = tmp_path / "scripts" / "tools" / "dx"
    copy.mkdir(parents=True)
    (copy / SCRIPT.name).write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    for lib in (REPO / "scripts" / "tools").glob("_lib_*.py"):
        (tmp_path / "scripts" / "tools" / lib.name).write_text(lib.read_text(encoding="utf-8"),
                                                                encoding="utf-8")
    root = _tree(tmp_path, {"tests/_a.py": '"""Alpha."""\n'}, _PAGE)
    script = copy / "gen_test_infra_table.py"

    def run_copy(*args):
        return subprocess.run([sys.executable, str(script), *args], cwd=root, env=_GIT_ENV,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    r = run_copy("--check")
    assert r.returncode == 1 and "DRIFT" in r.stderr, (r.returncode, r.stderr)
    r = run_copy()
    assert r.returncode == 0 and "WROTE" in r.stdout, (r.returncode, r.stdout, r.stderr)
    r = run_copy("--check")
    assert r.returncode == 0, (r.returncode, r.stderr)
    (root / "tests" / "_bad.py").write_text("x = 1\n", encoding="utf-8")
    r = run_copy("--check")
    assert r.returncode == 0, ("an untracked file was read", r.returncode, r.stderr)
    _git(root, "add", "tests/_bad.py")
    r = run_copy("--check")
    assert r.returncode == 2 and "no module docstring" in r.stderr, (r.returncode, r.stderr)


def test_the_cli_refuses_a_tree_that_is_not_a_git_work_tree(tmp_path):
    copy = tmp_path / "scripts" / "tools" / "dx"
    copy.mkdir(parents=True)
    (copy / SCRIPT.name).write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    for lib in (REPO / "scripts" / "tools").glob("_lib_*.py"):
        (tmp_path / "scripts" / "tools" / lib.name).write_text(lib.read_text(encoding="utf-8"),
                                                                encoding="utf-8")
    _write(tmp_path, gen.DOC_REL, _PAGE)
    env = {**_GIT_ENV, "GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}
    r = subprocess.run([sys.executable, str(copy / SCRIPT.name), "--check"], cwd=tmp_path,
                       env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 2 and "git work tree" in r.stderr, (r.returncode, r.stderr)
