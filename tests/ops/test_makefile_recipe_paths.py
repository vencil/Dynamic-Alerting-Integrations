"""Every repo file a Makefile recipe RUNS exists (#5021 PR-5b).

A recipe that runs `python3 scripts/tools/x.py` keeps "working" in review
after x.py moves or is deleted: make only finds out when someone types the
target, and a target nobody types for a while (a release step, a one-off
migration) rots unseen. #5021 moved and deleted scripts by the dozen; this
asks make's own rule database (`make --print-data-base`, so an included `.mk`
or an `$(eval)`-generated rule is read too) for every recipe and checks each
path it runs.

"Runs" means a path in COMMAND position, nothing looser: the first word of a
simple command (`./scripts/run_load.sh`), or the first operand of an
interpreter word — python / python3 (after its `-X utf8`-style flags), bash,
sh, node, `go run`, `source` / `.`. A path that is only an argument (an output
file, a `--config-dir`, an `echo`ed example) is not run and not checked:
reading every path-shaped word flagged generated outputs and usage examples.
A word holding make or shell expansion (`$`), a glob or a pattern (`*`, `%`)
is not a literal path and is skipped — an assembled name cannot be checked
without running the recipe.

⚠️ The recipe reader is tests/ops/test_makefile_hook_targets.py's `recipes()`;
#5021 PR-6 moves the make-database readers to one shared helper, and this
module should then import it from there.
"""
from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from test_makefile_hook_targets import recipes

REPO = Path(__file__).resolve().parents[2]

needs_make = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("make") is None,
    reason="needs GNU make to answer for its own rule database")

_OPERATORS = {"&&", "||", ";", "|", "&", "(", ")", ";;", "|&"}
_KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "{", "}",
             "exec", "command", "time"}
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PYTHON = re.compile(r"^python(?:3(?:\.\d+)?)?$")
_INTERPRETERS = {"bash", "sh", "node", "source", "."}
# Flags of an interpreter that take a value (`python3 -X utf8 x.py`), and the
# ones after which no file runs (a module, an inline program).
_FLAG_WITH_VALUE = {"-X", "-W"}
_NO_FILE_FLAGS = {"-m", "-c", "-e", "-p"}
# A prefix that only sets up the environment (`$(DA_GUARD_ENV) python3 …`).
_ENV_PREFIX = re.compile(r"^\$[A-Z_]+_ENV$|^env$")


def _logical(lines: list[str]) -> list[str]:
    """Recipe lines with backslash continuations joined."""
    out, buf = [], ""
    for ln in lines:
        if ln.rstrip().endswith("\\"):
            buf += ln.rstrip()[:-1] + " "
            continue
        out.append(buf + ln)
        buf = ""
    if buf:
        out.append(buf)
    return out


def _mask_make_expansions(line: str) -> str:
    """Each `$(…)` / `${…}` (nested, as make writes them) becomes `$NAME` for
    a plain variable and `$_` otherwise, so its commas and parentheses are not
    read as shell syntax."""
    out, i = [], 0
    while i < len(line):
        if line[i] == "$" and i + 1 < len(line) and line[i + 1] in "({":
            close = {"(": ")", "{": "}"}[line[i + 1]]
            depth, j = 1, i + 2
            while j < len(line) and depth:
                if line[j] == line[i + 1]:
                    depth += 1
                elif line[j] == close:
                    depth -= 1
                j += 1
            inner = line[i + 2:j - 1]
            out.append("$" + inner if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", inner) else "$_")
            i = j
            continue
        out.append(line[i])
        i += 1
    return "".join(out)


def _commands(line: str) -> list[list[str]]:
    """Simple commands of one recipe line as word lists (quotes respected)."""
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = "#"
    try:
        tokens = list(lexer)
    except ValueError:  # an unbalanced quote: read nothing rather than guess
        return []
    out, cur = [], []
    for tok in tokens:
        if tok in _OPERATORS:
            out.append(cur)
            cur = []
        else:
            cur.append(tok)
    out.append(cur)
    return [c for c in out if c]


def _is_literal_path(word: str) -> bool:
    return "/" in word and not any(c in word for c in "$*%?[{,") and not word.startswith("-")


def invoked_paths(recipe: list[str]) -> list[str]:
    """Repo-relative paths a recipe runs, in order. PURE.

    A literal `cd <dir>` earlier on the same logical line makes later run
    paths relative to that directory (`cd components/x && go run ./cmd/y`)."""
    out = []
    for line in _logical(recipe):
        line = line.lstrip("@-+ \t")
        if line.startswith("#"):
            continue
        cwd = ""
        for words in _commands(_mask_make_expansions(line)):
            while words and (_ASSIGNMENT.match(words[0]) or _ENV_PREFIX.match(words[0])
                             or words[0] in _KEYWORDS):
                words = words[1:]
            if not words:
                continue
            head, rest = words[0], words[1:]
            if head == "cd":
                target = rest[0] if rest else ""
                cwd = (target.rstrip("/") + "/") if _is_literal_path(target + "/") else ""
                continue
            if _is_literal_path(head):
                out.append(cwd + head)
                continue
            if head == "go" and rest[:1] == ["run"]:
                rest = rest[1:]
            elif not (_PYTHON.match(head) or head in _INTERPRETERS):
                continue
            while rest and rest[0].startswith("-"):
                flag = rest.pop(0)
                if flag in _NO_FILE_FLAGS:
                    rest = []
                elif flag in _FLAG_WITH_VALUE and rest:
                    rest.pop(0)
            if rest and _is_literal_path(rest[0]):
                out.append(cwd + rest[0])
    return [p.replace("/./", "/").removeprefix("./") for p in out]


def missing(targets: dict[str, list[str]], root: Path) -> list[str]:
    """One message per run path that is not in the tree. PURE but for `exists`."""
    out = []
    for target in sorted(targets):
        for path in invoked_paths(targets[target]):
            if path.startswith("/") or "/.." in "/" + path:
                continue  # absolute or climbing out: not a repo path
            if not (root / path).exists():
                out.append(f"{target}: runs {path}, which does not exist")
    return out


def _database() -> dict[str, list[str]]:
    proc = subprocess.run(["make", "--print-data-base", "--question"], cwd=REPO,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=False, timeout=120)
    assert proc.returncode in (0, 1), proc.stderr
    return recipes(proc.stdout)


@needs_make
def test_every_path_a_recipe_runs_exists() -> None:
    targets = _database()
    paths = {p for body in targets.values() for p in invoked_paths(body)}
    # Anti-vacuity: the reader must still find the run paths it was written on.
    assert {"scripts/run_load.sh", "scripts/ops/dx_run.py"} <= paths, sorted(paths)[:20]
    problems = missing(targets, REPO)
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("line, want", [
    ("@python3 scripts/tools/a.py --ci", ["scripts/tools/a.py"]),
    ("$(DA_GUARD_ENV) python3 -X utf8 scripts/tools/b.py", ["scripts/tools/b.py"]),
    ("@bash ./scripts/ops/c.sh arg", ["scripts/ops/c.sh"]),
    ("./scripts/run_load.sh --tenant x", ["scripts/run_load.sh"]),
    ("cd tools && node scripts/d.mjs", ["tools/scripts/d.mjs"]),
    ("cd components/t && go run ./cmd/gen", ["components/t/cmd/gen"]),
    ("@# a comment naming python3 scripts/old.py", []),
    ("bash -c 'set -e; python3 scripts/inner.py'", []),
    ("kubectl exec -n $(TENANT) deploy/db -- sh", []),
    ("pytest $(if $(findstring x,$(A)),--cov-report=html:.build/h) -q", []),
    ("node -p \"require('./x/y.json')\"", []),
    ("X=1 go run ./components/x/cmd/main.go", ["components/x/cmd/main.go"]),
    ("if [ -f y ]; then bash scripts/e.sh; fi", ["scripts/e.sh"]),
    ("python3 scripts/f.py \\", ["scripts/f.py"]),
    ("@echo 'run python3 scripts/never.py'", []),
    ("python3 -m pytest tests/ops -q", []),
    ("python3 scripts/tools/check_$(NAME).py", []),
    ("cp scripts/a.sh out/", []),
    ("mkdir -p docs/out", []),
])
def test_reader_finds_only_run_paths(line: str, want: list[str]) -> None:
    assert invoked_paths([line, "  --flag"] if line.endswith("\\") else [line]) == want


def test_planted_missing_path_is_red(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "here.sh").write_text("", encoding="utf-8")
    targets = {"ok": ["@bash scripts/here.sh"], "gone": ["@python3 scripts/gone.py --ci"]}
    assert missing(targets, tmp_path) == ["gone: runs scripts/gone.py, which does not exist"]
