"""Tests for scripts/tools/lint/_shipped_set.py — the computed da-tools shipped set.

The set build.sh copies into the image is computed, not listed: the scripts of
entrypoint.py's COMMANDS (plus NON_COMMAND_ENTRIES), their import closure over
scripts/tools, and each module's SHIPS_WITH. These tests pin each of those
three steps on a synthetic tree, every way the computation refuses to answer
(it raises, it never returns a smaller set), the git-ref reader the image-pin
gate uses for tags, the CLI build.sh runs, and the real tree.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_LINT_DIR = str(REPO_ROOT / "scripts" / "tools" / "lint")
if _LINT_DIR not in sys.path:
    sys.path.insert(0, _LINT_DIR)

import _shipped_set as ss  # noqa: E402


# ── a synthetic checkout ───────────────────────────────────────────────────

_ENTRY_HEAD = """from typing import NamedTuple


class Cmd(NamedTuple):
    script: str
    stage: str
    zh: str
    en: str


STAGES = {"g": ("G", "組", "Group")}
"""


def _entrypoint(commands: "dict[str, str]") -> str:
    rows = "".join(f'    "{name}": Cmd("{script}", "g", "甲", "A"),\n'
                   for name, script in commands.items())
    return _ENTRY_HEAD + "COMMANDS = {\n" + rows + "}\n"


def _tree(root: Path, files: "dict[str, str | bytes]",
          commands: "dict[str, str] | None" = None) -> Path:
    """Write *files* (repo-relative) and an entrypoint with *commands*."""
    files = dict(files)
    files.setdefault(ss.ENTRYPOINT, _entrypoint(commands or {"foo": "foo.py"}))
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, bytes):
            path.write_bytes(body)
        else:
            path.write_text(body, encoding="utf-8")
    return root


@pytest.fixture(autouse=True)
def _no_real_non_command_entries(monkeypatch, request):
    """The real NON_COMMAND_ENTRIES name files a synthetic tree does not have."""
    if request.cls is not TestRealTree:
        monkeypatch.setattr(ss, "NON_COMMAND_ENTRIES", ())


def _problems(root: Path) -> "list[str]":
    with pytest.raises(ss.ShippedSetError) as exc:
        ss.compute_tree(root)
    return exc.value.problems


# ── 1. entries and the import closure ──────────────────────────────────────

class TestClosure:

    def test_imports_are_followed_wherever_they_sit(self, tmp_path):
        """Function-level and try/except imports fail in the image just the
        same, so they count; the standard library and an unrelated module do
        not ship."""
        _tree(tmp_path, {
            "scripts/tools/ops/foo.py": (
                "import os\nimport _lib_a\n"
                "def f():\n    from _lib_b import x\n"),
            "scripts/tools/_lib_a.py": "try:\n    import _lib_c\nexcept ImportError:\n    pass\n",
            "scripts/tools/lint/_lib_b.py": "x = 1\n",
            "scripts/tools/dx/_lib_c.py": "",
            "scripts/tools/_lib_unused.py": "",
        })
        shipped = ss.compute_tree(tmp_path)
        assert shipped.files == (
            "scripts/tools/_lib_a.py", "scripts/tools/dx/_lib_c.py",
            "scripts/tools/lint/_lib_b.py", "scripts/tools/ops/foo.py")
        assert shipped.reasons["scripts/tools/ops/foo.py"] == "command `foo`"
        assert shipped.reasons["scripts/tools/dx/_lib_c.py"] == \
            "imported by scripts/tools/_lib_a.py"

    def test_a_module_deeper_than_one_level_is_not_a_module(self, tmp_path):
        """The tools put scripts/tools and its direct subdirectories on
        sys.path, nothing deeper; a name only found deeper is not ours."""
        _tree(tmp_path, {
            "scripts/tools/ops/foo.py": "import _deep\n",
            "scripts/tools/ops/sub/_deep.py": "",
        })
        assert ss.compute_tree(tmp_path).files == ("scripts/tools/ops/foo.py",)

    def test_command_scripts_resolve_only_in_the_dispatchers_dirs(self, tmp_path):
        """entrypoint looks in ops/, dx/ and scripts/tools; a script that only
        exists under lint/ is not a command the image can run."""
        _tree(tmp_path, {"scripts/tools/lint/foo.py": ""})
        [problem] = _problems(tmp_path)
        assert "command 'foo' runs 'foo.py'" in problem
        assert "found none" in problem

    def test_a_missing_command_script_is_an_error(self, tmp_path):
        _tree(tmp_path, {}, commands={"ghost": "ghost.py"})
        assert "command 'ghost'" in _problems(tmp_path)[0]

    def test_a_command_script_in_two_dirs_is_an_error(self, tmp_path):
        _tree(tmp_path, {"scripts/tools/ops/foo.py": "",
                         "scripts/tools/dx/foo.py": ""})
        assert "not exactly one file" in _problems(tmp_path)[0]

    def test_an_ambiguous_import_is_an_error(self, tmp_path):
        """The image is flat: only one of two same-named modules could ship."""
        _tree(tmp_path, {
            "scripts/tools/ops/foo.py": "import _lib_x\n",
            "scripts/tools/ops/_lib_x.py": "",
            "scripts/tools/dx/_lib_x.py": "",
        })
        [problem] = _problems(tmp_path)
        assert "imports _lib_x, which is more than one file" in problem

    def test_no_commands_table_is_an_error_not_an_empty_set(self, tmp_path):
        _tree(tmp_path, {ss.ENTRYPOINT: "COMMAND_MAP = {'foo': 'foo.py'}\n"})
        assert "no COMMANDS table" in _problems(tmp_path)[0]

    def test_a_missing_entrypoint_is_an_error(self, tmp_path):
        assert "does not exist" in _problems(tmp_path)[0]


# ── 2. SHIPS_WITH ──────────────────────────────────────────────────────────

class TestShipsWith:

    def test_a_declared_data_file_ships_with_its_reason(self, tmp_path):
        _tree(tmp_path, {
            "scripts/tools/ops/foo.py": 'SHIPS_WITH = ("k8s/x.yaml",)\n',
            "k8s/x.yaml": "a: 1\n",
        })
        shipped = ss.compute_tree(tmp_path)
        assert shipped.reasons["k8s/x.yaml"] == \
            "SHIPS_WITH of scripts/tools/ops/foo.py"
        assert shipped.repo_data_files() == ("k8s/x.yaml",)
        assert shipped.tool_paths() == ("ops/foo.py",)

    def test_a_declared_module_is_an_entry(self, tmp_path):
        """A module loaded by path (spec_from_file_location) has no import for
        the closure to see; declared, its own imports follow."""
        _tree(tmp_path, {
            "scripts/tools/ops/foo.py": 'SHIPS_WITH = ["scripts/tools/dx/bar.py"]\n',
            "scripts/tools/dx/bar.py": "import _lib_bar\n",
            "scripts/tools/_lib_bar.py": "",
        })
        assert "scripts/tools/_lib_bar.py" in ss.compute_tree(tmp_path).files

    def test_an_annotated_declaration_counts(self, tmp_path):
        _tree(tmp_path, {
            "scripts/tools/ops/foo.py": 'SHIPS_WITH: tuple = ("d.json",)\n',
            "d.json": "{}",
        })
        assert "d.json" in ss.compute_tree(tmp_path).files

    @pytest.mark.parametrize("decl,why", [
        ('SHIPS_WITH = ("k8s/" + "x.yaml",)\n', "not a literal"),
        ("SHIPS_WITH = PATHS\n", "a name"),
        ('SHIPS_WITH = "k8s/x.yaml"\n', "a bare string, not a tuple"),
        ("SHIPS_WITH = (1,)\n", "not strings"),
    ])
    def test_an_unreadable_declaration_is_an_error(self, tmp_path, decl, why):
        _tree(tmp_path, {"scripts/tools/ops/foo.py": decl, "k8s/x.yaml": ""})
        [problem] = _problems(tmp_path)
        assert "must be a literal tuple" in problem, why

    def test_two_declarations_are_an_error(self, tmp_path):
        _tree(tmp_path, {"scripts/tools/ops/foo.py":
                         'SHIPS_WITH = ("a",)\nSHIPS_WITH = ("b",)\n'})
        assert "assigned 2 times" in _problems(tmp_path)[0]

    @pytest.mark.parametrize("dep", [
        "k8s/missing.yaml", "/etc/passwd", "../outside.yaml", "k8s/./x.yaml",
        "k8s\\x.yaml", "",
    ])
    def test_a_path_that_is_not_an_existing_repo_file_is_an_error(self, tmp_path, dep):
        _tree(tmp_path, {"scripts/tools/ops/foo.py": f"SHIPS_WITH = ({dep!r},)\n",
                         "k8s/x.yaml": ""})
        [problem] = _problems(tmp_path)
        assert "not an existing repo-relative file" in problem

    def test_a_function_level_assignment_is_not_a_declaration(self, tmp_path):
        """Only the module-level literal is read: that is the one a reader of
        the module finds at the top of the file."""
        _tree(tmp_path, {"scripts/tools/ops/foo.py":
                         'def f():\n    SHIPS_WITH = ("k8s/x.yaml",)\n',
                         "k8s/x.yaml": ""})
        assert "k8s/x.yaml" not in ss.compute_tree(tmp_path).files

    def test_two_files_with_one_basename_is_an_error(self, tmp_path):
        """Both would land at /opt/da-tools/<name>; one would overwrite the other."""
        _tree(tmp_path, {
            "scripts/tools/ops/foo.py": 'SHIPS_WITH = ("a/x.yaml", "b/x.yaml")\n',
            "a/x.yaml": "", "b/x.yaml": "",
        })
        [problem] = _problems(tmp_path)
        assert "would all land at /opt/da-tools/x.yaml" in problem


# ── 3. unreadable sources, and errors reported together ────────────────────

class TestUnreadable:

    @pytest.mark.parametrize("payload,kind", [
        (b"def f(:\n    pass\n", "SyntaxError"),
        (b"# \xe9\xe9\xe9 not utf-8\n", "SyntaxError"),
    ])
    def test_an_unparseable_module_is_an_error_not_a_traceback(
            self, tmp_path, payload, kind):
        _tree(tmp_path, {"scripts/tools/ops/foo.py": payload})
        [problem] = _problems(tmp_path)
        assert "scripts/tools/ops/foo.py: cannot parse" in problem
        assert kind in problem

    def test_a_bom_prefixed_module_is_read(self, tmp_path):
        """Python runs it (rc 0); refusing it would be a false red."""
        _tree(tmp_path, {
            "scripts/tools/ops/foo.py": b"\xef\xbb\xbfimport _lib_a\n",
            "scripts/tools/_lib_a.py": "",
        })
        assert "scripts/tools/_lib_a.py" in ss.compute_tree(tmp_path).files

    def test_an_unreadable_file_is_reported(self, tmp_path, monkeypatch):
        _tree(tmp_path, {"scripts/tools/ops/foo.py": "import _lib_a\n",
                         "scripts/tools/_lib_a.py": ""})
        real = Path.read_bytes

        def read_bytes(self):
            if self.name == "_lib_a.py":
                raise PermissionError("simulated")
            return real(self)

        monkeypatch.setattr(Path, "read_bytes", read_bytes)
        [problem] = _problems(tmp_path)
        assert "_lib_a.py: cannot read" in problem

    def test_every_problem_is_reported_at_once(self, tmp_path):
        _tree(tmp_path, {
            "scripts/tools/ops/foo.py": 'import _lib_a\nSHIPS_WITH = ("nope",)\n',
            "scripts/tools/_lib_a.py": "SHIPS_WITH = (x,)\n",
        }, commands={"foo": "foo.py", "ghost": "ghost.py"})
        problems = _problems(tmp_path)
        assert len(problems) == 3, problems


# ── 4. NON_COMMAND_ENTRIES ─────────────────────────────────────────────────

class TestNonCommandEntries:

    def test_a_declared_entry_ships_with_its_reason(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ss, "NON_COMMAND_ENTRIES", (
            ("scripts/tools/ops/_daemon.py", "a daemon"),))
        _tree(tmp_path, {"scripts/tools/ops/foo.py": "",
                         "scripts/tools/ops/_daemon.py": "import _lib_d\n",
                         "scripts/tools/_lib_d.py": ""})
        shipped = ss.compute_tree(tmp_path)
        assert shipped.reasons["scripts/tools/ops/_daemon.py"] == "a daemon"
        assert "scripts/tools/_lib_d.py" in shipped.files

    def test_a_missing_entry_is_an_error(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ss, "NON_COMMAND_ENTRIES", (
            ("scripts/tools/ops/_gone.py", "a daemon"),))
        _tree(tmp_path, {"scripts/tools/ops/foo.py": ""})
        assert "NON_COMMAND_ENTRIES names scripts/tools/ops/_gone.py" in \
            _problems(tmp_path)[0]


# ── 5. a git ref is read the way the working tree is ───────────────────────

def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t",
                    "-c", "commit.gpgsign=false", *args],
                   cwd=root, check=True, capture_output=True, timeout=60)


def test_a_ref_is_computed_from_its_own_tree_not_the_working_tree(tmp_path):
    _tree(tmp_path, {
        "scripts/tools/ops/foo.py": 'import _lib_a\nSHIPS_WITH = ("k8s/x.yaml",)\n',
        "scripts/tools/_lib_a.py": "", "k8s/x.yaml": "",
    })
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "c")
    committed = ss.compute_tree(tmp_path)
    # the working tree moves on; the ref must not
    (tmp_path / "scripts/tools/ops/foo.py").write_text("", encoding="utf-8")
    assert ss.compute_tree(tmp_path).files == ("scripts/tools/ops/foo.py",)
    assert ss.compute_at_ref("HEAD", tmp_path) == committed


def test_a_ref_carrying_this_module_is_computed_by_its_own_copy(tmp_path):
    """A tag is judged by the rules its build.sh ran, not this checkout's: a
    later NON_COMMAND_ENTRIES the tag lacks would refuse every pin on it, one
    it had but did not ship would pass. The tag's copy here prints a fixed
    answer; the checkout's rules would compute foo.py and _lib_a.py."""
    _tree(tmp_path, {
        "scripts/tools/ops/foo.py": "import _lib_a\n",
        "scripts/tools/_lib_a.py": "",
        ss.SELF: ("import sys\n"
                  "assert sys.argv[1:3] == ['--root', sys.argv[2]]\n"
                  "print('scripts/tools/ops/foo.py\\tthe tag says so')\n"),
    })
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "c")
    got = ss.compute_at_ref("HEAD", tmp_path)
    assert dict(got.reasons) == {"scripts/tools/ops/foo.py": "the tag says so"}


@pytest.mark.parametrize("body, match", [
    ("import sys\nsys.exit(2)\n", "exit 2"),
    ("pass\n", "printed no files"),
    ("print('no tab here')\n", "unreadable line"),
], ids=["fails", "silent", "garbled"])
def test_a_refs_own_copy_that_does_not_answer_is_an_error(tmp_path, body, match):
    _tree(tmp_path, {"scripts/tools/ops/foo.py": "", ss.SELF: body})
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "c")
    with pytest.raises(ss.ShippedSetError, match=match):
        ss.compute_at_ref("HEAD", tmp_path)


def test_an_unknown_ref_is_an_error(tmp_path):
    _tree(tmp_path, {"scripts/tools/ops/foo.py": ""})
    _git(tmp_path, "init", "-q")
    with pytest.raises(ss.ShippedSetError, match="git ls-tree"):
        ss.compute_at_ref("no-such-ref", tmp_path)


# ── 6. the CLI build.sh runs ───────────────────────────────────────────────

class TestCLI:

    def test_prints_one_path_per_line(self, tmp_path, capsys):
        _tree(tmp_path, {"scripts/tools/ops/foo.py": 'SHIPS_WITH = ("d.json",)\n',
                         "d.json": "{}"})
        assert ss.main(["--root", str(tmp_path)]) == 0
        assert capsys.readouterr().out == "d.json\nscripts/tools/ops/foo.py\n"

    def test_why_adds_the_reason(self, tmp_path, capsys):
        _tree(tmp_path, {"scripts/tools/ops/foo.py": ""})
        assert ss.main(["--root", str(tmp_path), "--why"]) == 0
        assert capsys.readouterr().out == "scripts/tools/ops/foo.py\tcommand `foo`\n"

    def test_an_uncomputable_set_exits_two_and_prints_nothing(self, tmp_path, capsys):
        """build.sh copies what is printed: a partial list must never reach it."""
        _tree(tmp_path, {}, commands={"ghost": "ghost.py"})
        assert ss.main(["--root", str(tmp_path)]) == 2
        out, err = capsys.readouterr()
        assert out == ""
        assert "command 'ghost'" in err


# ── 7. the real tree ───────────────────────────────────────────────────────

class TestRealTree:

    def test_it_computes_and_covers_every_command(self):
        sys.path.insert(0, _LINT_DIR)
        from _lint_helpers import parse_command_map
        shipped = ss.compute_tree()
        missing = set(parse_command_map().values()) - shipped.basenames
        assert not missing, missing

    def test_non_command_entries_exist_say_why_and_ship(self):
        shipped = ss.compute_tree()
        assert ss.NON_COMMAND_ENTRIES, "the reconciler daemon is a non-command entry"
        for path, why in ss.NON_COMMAND_ENTRIES:
            assert why.strip(), path
            assert shipped.reasons.get(path) == why, path

    def test_the_path_loaded_module_ships_through_its_declaration(self):
        """tenant_verify loads describe_tenant with spec_from_file_location:
        no import names it, so only the SHIPS_WITH carries it into the image."""
        assert ss.compute_tree().reasons["scripts/tools/dx/describe_tenant.py"] == \
            "SHIPS_WITH of scripts/tools/dx/tenant_verify.py"
        src = (REPO_ROOT / "scripts/tools/dx/tenant_verify.py").read_text(encoding="utf-8")
        import ast
        assert ss.ships_with_of(ast.parse(src), "tenant_verify.py") == (
            "scripts/tools/dx/describe_tenant.py",)

    def test_the_cli_prints_what_compute_tree_returns(self):
        """build.sh runs the CLI; every other reader calls compute_tree."""
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/tools/lint/_shipped_set.py")],
            capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert proc.returncode == 0, proc.stderr
        assert tuple(proc.stdout.splitlines()) == ss.compute_tree().files
