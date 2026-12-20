"""Every repo file a Makefile recipe RUNS exists (#5021 PR-5b).

A recipe that runs `python3 scripts/tools/x.py` keeps "working" in review
after x.py moves or is deleted: make only finds out when someone types the
target, and a target nobody types for a while (a release step, a one-off
migration) rots unseen. #5021 moved and deleted scripts by the dozen; this
asks make's own rule database (`make --print-data-base`, so an included `.mk`
or an `$(eval)`-generated rule is read too) for every recipe and checks each
path it runs.

Which words are checked: every literal path on a command line that is run or
handed to something that runs it, not only the first one. A wrapper puts the
real program in the second position (`bash scripts/ops/with_da_binaries.sh
python3 ./scripts/tools/dx/describe_tenant.py`), so stopping at the first path
would leave the wrapped one unchecked. Concretely, per simple command:

- the command word itself when it is a path (`./scripts/run_load.sh`);
- for an interpreter (python / python3, bash, sh, node, `go run`, `source` /
  `.`) its first operand, after its flags, with or without a `/`
  (`cd tests/e2e-bench && python3 aggregate.py`);
- and anywhere on the line, every path whose name says it is a program
  (`.py`, `.sh`, `.bash`, `.mjs`, `.js`, `.go`, `.bat`, `.ps1`) — the
  wrapped program, a script handed as an argument.

Shell command substitution (`$$(sh scripts/ops/x.sh)`, bare or in double
quotes, resolved against the directory of any `cd` before it), the string of
a `bash -c` / `sh -c`, and the command a wrapper script is handed are read
as commands too (also a `$$(…)` single-quoted inside a `bash -c '…'` string,
which is that inner shell's substitution); elsewhere inside single quotes
`$$(` is text. Skipped: the arguments of
`echo` / `printf` (a usage example, not a run), the word after a `>` / `>>`
redirect (an output), and any word holding make or shell expansion (`$`), a
glob or a pattern (`*`, `%`) — an assembled name cannot be checked without
running the recipe. A data path (`--config-dir conf.d/x`, `cp conf/a.yaml
out/`) is not checked: reading every path-shaped word flagged generated
outputs.

The recipes come from scripts/tools/_lib_makefile.py, the one reader of
make's rule database (#5021 PR-6a).
"""
from __future__ import annotations

import re
import shlex
import shutil
import sys
from pathlib import Path

import pytest

import _lib_makefile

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
# A path whose name says it is a program; checked wherever it sits on the line.
_PROGRAM_SUFFIXES = (".py", ".sh", ".bash", ".mjs", ".js", ".go", ".bat", ".ps1")
_PRINTERS = {"echo", "printf"}
_REDIRECTS = {">", ">>", "2>", "&>", "<"}
_SHELLS = {"bash", "sh"}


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


_SUB_MARK = re.compile(r"__SUB(\d+)__")


def _split_substitutions(line: str) -> tuple[str, list[str]]:
    """Pull each `$$(cmd …)` — shell command substitution as make writes it,
    bare or in double quotes — out of the line: the line keeps a
    `$__SUB<n>__` mark in its place, and the bodies come back to be read as
    command lines of their own where the mark sits (after any earlier `cd`).
    Inside single quotes `$$(` is text, not a substitution."""
    bodies, out, i = [], [], 0
    quote = ""
    while i < len(line):
        ch = line[i]
        if ch in "'\"" and (not quote or quote == ch):
            quote = "" if quote else ch
        if quote != "'" and line.startswith("$$(", i):
            depth, j = 1, i + 3
            while j < len(line) and depth:
                depth += {"(": 1, ")": -1}.get(line[j], 0)
                j += 1
            out.append(f"$__SUB{len(bodies)}__")
            bodies.append(line[i + 3:j - 1])
            i = j
            continue
        out.append(line[i])
        i += 1
    return "".join(out), bodies


def _mask_make_expansions(line: str) -> str:
    """Each `$(…)` / `${…}` (nested, as make writes them) becomes `$NAME` for
    a plain variable and `$_` otherwise, so its commas and parentheses are not
    read as shell syntax. `$$` is make's escaped dollar, a `$` for the shell:
    left as it is, so a `$$(cmd)` that `_split_substitutions` did not take out
    (single-quoted here, a command of a `bash -c '…'` string) still reaches
    the reading of that string."""
    out, i = [], 0
    while i < len(line):
        if line.startswith("$$", i):
            out.append("$$")
            i += 2
            continue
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


def _is_literal_word(word: str) -> bool:
    return bool(word) and not any(c in word for c in "$*%?[{,") and not word.startswith("-")


def _is_literal_path(word: str) -> bool:
    return "/" in word and _is_literal_word(word)


def _starts_command(word: str) -> bool:
    return (_is_literal_path(word) or bool(_PYTHON.match(word)) or word in _INTERPRETERS
            or word == "go")


def _paths_of(words: list[str], cwd: str) -> list[str]:
    """Run paths of one simple command (keywords and env prefix already off)."""
    head, rest = words[0], words[1:]
    out: list[str] = []
    if _is_literal_path(head):
        out.append(cwd + head)
    elif head == "go" and rest[:1] == ["run"] or _PYTHON.match(head) or head in _INTERPRETERS:
        operands = rest[1:] if head == "go" else list(rest)
        while operands and operands[0].startswith("-"):
            flag = operands.pop(0)
            if head in _SHELLS and flag == "-c" and operands:
                out += invoked_paths([operands[0]], cwd)
                operands = []
            elif flag in _NO_FILE_FLAGS:
                operands = []
            elif flag in _FLAG_WITH_VALUE and operands:
                operands.pop(0)
        # An interpreter's file operand is a path even without a `/`
        # (`cd tests/e2e-bench && python3 aggregate.py`).
        if operands and _is_literal_word(operands[0]):
            out.append(cwd + operands[0])
            # A wrapper runs the command that follows it
            # (`bash scripts/ops/dx-run.sh bash -c '…'`).
            if len(operands) > 1 and _starts_command(operands[1]):
                out += _paths_of(operands[1:], cwd)
    if head in _PRINTERS:
        return out
    skip_next = False
    for word in rest:
        if skip_next:
            skip_next = False
            continue
        if word in _REDIRECTS:
            skip_next = True
            continue
        if not any(c.isspace() for c in word) and _is_literal_path(word) \
                and word.endswith(_PROGRAM_SUFFIXES) \
                and cwd + word not in out:
            out.append(cwd + word)
    return out


def invoked_paths(recipe: list[str], cwd: str = "") -> list[str]:
    """Repo-relative paths a recipe runs, in order (see module docstring). PURE.

    A literal `cd <dir>` earlier on the same logical line makes later run
    paths relative to that directory (`cd components/x && go run ./cmd/y`)."""
    out = []
    for line in _logical(recipe):
        line = line.lstrip("@-+ \t")
        if line.startswith("#"):
            continue
        line, bodies = _split_substitutions(line)
        here = cwd
        for words in _commands(_mask_make_expansions(line)):
            for n in (int(m) for w in words for m in _SUB_MARK.findall(w)):
                if n < len(bodies):  # a `bash -c` string re-read: marks are the caller's
                    out += [p for p in invoked_paths([bodies[n]], here) if p not in out]
            while words and (_ASSIGNMENT.match(words[0]) or _ENV_PREFIX.match(words[0])
                             or words[0] in _KEYWORDS):
                words = words[1:]
            if not words:
                continue
            if words[0] == "cd":
                target = words[1] if len(words) > 1 else ""
                here = (target.rstrip("/") + "/") if _is_literal_path(target + "/") else ""
                continue
            for path in _paths_of(words, here):
                if path not in out:
                    out.append(path)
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


@needs_make
def test_every_path_a_recipe_runs_exists() -> None:
    targets = _lib_makefile.recipes(REPO)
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
    ("bash -c 'set -e; python3 scripts/inner.py'", ["scripts/inner.py"]),
    # wrapped commands: the program in the second position is checked too
    ("bash scripts/ops/with_da_binaries.sh python3 ./scripts/tools/dx/d.py",
     ["scripts/ops/with_da_binaries.sh", "scripts/tools/dx/d.py"]),
    ("@bash scripts/ops/dx-run.sh bash -c 'pip install x; python3 tests/c/run.py'",
     ["scripts/ops/dx-run.sh", "tests/c/run.py"]),
    ("bash scripts/ops/dx-run.sh bash scripts/ops/dc_go_test.sh",
     ["scripts/ops/dx-run.sh", "scripts/ops/dc_go_test.sh"]),
    ("go build -o .build/x $$(sh scripts/ops/da_tools_go_binaries.sh)",
     ["scripts/ops/da_tools_go_binaries.sh"]),
    ('@bins="$$(sh scripts/ops/g.sh)" && for b in $$bins; do touch "x/$$b"; done',
     ["scripts/ops/g.sh"]),
    ("python3 scripts/a.py --hook scripts/b.sh > out/c.py", ["scripts/a.py", "scripts/b.sh"]),
    # quoting: single quotes make `$$(` text; double quotes keep it a substitution
    ("@echo '$$(python3 scripts/never.py)'", []),
    ('x="$$(python3 scripts/q.py)"', ["scripts/q.py"]),
    ('bash -c "y=$$(sh scripts/r.sh)"', ["scripts/r.sh"]),
    # a single-quoted `bash -c` string: its `$$(…)` is the inner shell's
    ("bash -c 'x=$$(python3 scripts/inner.py)'", ["scripts/inner.py"]),
    ("@bash -c 'set -e; y=$$(sh scripts/a.sh); python3 scripts/b.py'",
     ["scripts/a.sh", "scripts/b.py"]),
    ("bash -c 'echo \"$$(python3 scripts/inner.py)\"'", ["scripts/inner.py"]),
    # ...but not a single-quoted one handed to anything else
    ("@printf '%s\\n' '$$(python3 scripts/never.py)'", []),
    ("grep -q '$$(python3 scripts/never.py)' out.txt", []),
    ("x=$${HOME}/bin && sh $$x/run.sh", []),
    # an interpreter's operand is a file even without a slash
    ("cd tests/e2e-bench && python3 aggregate.py", ["tests/e2e-bench/aggregate.py"]),
    ("bash run.sh --fast", ["run.sh"]),
    # a substitution runs where it sits: after the `cd`
    ("cd tools && bins=$$(sh scripts/list.sh)", ["tools/scripts/list.sh"]),
    ("kubectl exec -n $(TENANT) deploy/db -- sh", []),
    ("pytest $(if $(findstring x,$(A)),--cov-report=html:.build/h) -q", []),
    ("node -p \"require('./x/y.json')\"", []),
    ("X=1 go run ./components/x/cmd/main.go", ["components/x/cmd/main.go"]),
    ("if [ -f y ]; then bash scripts/e.sh; fi", ["scripts/e.sh"]),
    ("python3 scripts/f.py \\", ["scripts/f.py"]),
    ("@echo 'run python3 scripts/never.py'", []),
    ("python3 -m pytest tests/ops -q", []),
    ("python3 scripts/tools/check_$(NAME).py", []),
    ("cp scripts/a.sh out/", ["scripts/a.sh"]),
    ("cp conf/a.yaml out/", []),
    ("mkdir -p docs/out", []),
])
def test_reader_finds_only_run_paths(line: str, want: list[str]) -> None:
    assert invoked_paths([line, "  --flag"] if line.endswith("\\") else [line]) == want


def test_planted_missing_path_is_red(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "here.sh").write_text("", encoding="utf-8")
    targets = {"ok": ["@bash scripts/here.sh"], "gone": ["@python3 scripts/gone.py --ci"],
               "wrapped": ["@bash scripts/here.sh python3 ./scripts/wrapped_gone.py"]}
    assert missing(targets, tmp_path) == [
        "gone: runs scripts/gone.py, which does not exist",
        "wrapped: runs scripts/wrapped_gone.py, which does not exist"]
