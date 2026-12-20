"""The one reader of this repo's Makefile: the files make reads, their text, and make's rule database.

Every test and tool that needs the Makefile asks here instead of opening the
root `Makefile` itself (#5021 PR-6a). The Makefile is to be split into
`make/*.mk` files pulled in with `include`; a reader that opens the root file
would then see only part of the rules, and would stay green while it does.
Readers that come through here see every file make reads, in the order make
reads them, with no change on their side.

Which files make reads is make's own answer, not a parse of `include` lines
here: `MAKEFILE_LIST` from `make --print-data-base` (an `include` written
through a variable, a `-include` of a missing file and an `$(eval)` are all
make's business). The same run gives the rule database: targets, their
prerequisites, their recipes as written (make prints recipes UNEXPANDED) and
the variables the makefiles define.

How make is asked, and why it runs nothing:

- the goal is a target defined on the command line (`--eval`) with no recipe
  and no prerequisite, so no recipe of the Makefile is a candidate to run, and
  `--question` would not run one anyway;
- ⚠️ reading a makefile still EXPANDS its immediate assignments, so every
  `VAR := $(shell …)` in it runs. Today that is two read-only commands
  (`scripts/ops/da_tools_go_binaries.sh --rows`, a `grep` of the chart's
  version), about 20 ms for the whole run, no docker, no network. A
  `$(shell …)` added to the Makefile runs here too: keep them read-only;
- make would also remake an included makefile that has a rule to build it;
  this repo has none, and a split into `make/*.mk` must not add one;
- `MAKEFLAGS` / `MAKEFILES` and the other variables a parent make passes down
  are dropped from the environment (a `make -n` above us would otherwise reach
  this run, and `MAKEFILES` adds makefiles), and `LC_ALL=C` keeps make's own
  markers (`# Files`, `recipe to execute`) in English.

A host without GNU make cannot answer at all: :class:`MakeUnavailable` is
raised, never an empty answer. An empty list of rules and a list nobody could
read look the same to a caller, and only one of them is good news.

Results are cached per root for the life of the process: make runs once per
tree, again only when the bytes of a makefile it read have changed (a test
that rewrites its fixture in place gets the new answer). ⚠️ A file that
appears later at a `-include`d path is not noticed; :func:`clear_cache`.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Mapping

REPO_ROOT = Path(__file__).resolve().parents[2]

#: The root makefile, relative to the tree's root. make is pointed at it by
#: name (`--file`), so a stray `GNUmakefile` / `makefile` beside it is not read.
MAKEFILE = "Makefile"

#: The goal make is asked to reach: defined with `--eval`, no recipe.
_GOAL = "__lib_makefile_database__"

#: What a parent make passes down, and what adds makefiles of its own.
_INHERITED = ("MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKELEVEL", "MAKEFILES",
              "MAKEOVERRIDES", "MAKE_TERMOUT", "MAKE_TERMERR", "LANGUAGE")

_SEC_VARIABLES = "# Variables"
_SEC_FILES = "# Files"
_RULE_LINE = re.compile(r"^[^\s#][^:=]*:(?!=)")
_RECIPE_FROM = re.compile(r"^#  recipe to execute \(from '(?P<file>[^']+)', line (?P<line>\d+)\):$")
_PHONY_MARK = "#  Phony target (prerequisite of .PHONY)."
_NOT_A_TARGET = "# Not a target:"
_VAR_ORIGIN = re.compile(r"^# (?P<origin>[a-z][a-z ]*?)(?: \(from '(?P<file>[^']+)', line (?P<line>\d+)\))?$")
_VAR_LINE = re.compile(r"^(?P<name>[^\s#=][^\s=]*?) (?P<op>::=|:=|=) ?(?P<value>.*)$")


class MakefileReadError(RuntimeError):
    """make could not give an answer for the tree: nothing was read."""


class MakeUnavailable(MakefileReadError):
    """There is no `make` on PATH, so neither the files nor the rules can be known."""


@dataclass(frozen=True)
class SourceLine:
    """One line of a file make reads. `path` is relative to the tree's root
    (POSIX separators) when the file is inside it; `lineno` counts from 1."""
    path: str
    lineno: int
    text: str


@dataclass(frozen=True)
class Rule:
    """One block of make's `# Files` section, as make printed it.

    `recipe` holds the recipe lines without their leading TAB and UNEXPANDED
    (`$(VAR)` and `$$` as written). `recipe_from` is the (file, line) make
    says the recipe came from, None for a rule without a recipe. `is_target`
    is False for the blocks make marks `# Not a target:` (a makefile, a file
    only named as a prerequisite)."""
    target: str
    prerequisites: tuple[str, ...]
    order_only: tuple[str, ...]
    recipe: tuple[str, ...]
    recipe_from: "tuple[str, int] | None"
    phony: bool
    is_target: bool


@dataclass(frozen=True)
class Variable:
    """A variable of make's `# Variables` section. `value` is as make printed
    it: expanded for a simple (`:=`) variable, as written for a recursive
    (`=` or `define`) one. `origin` is make's word for where it came from
    (`makefile`, `environment`, `default`, `automatic`, `command line` …);
    `source` is (file, line) for one a makefile set."""
    name: str
    value: str
    flavor: str  # "simple" | "recursive"
    origin: str
    source: "tuple[str, int] | None"


@dataclass(frozen=True)
class MakeDatabase:
    """make's answer for one tree."""
    root: Path
    raw: str
    #: The makefiles make read, in its reading order, as make names them
    #: (relative to `root` unless included by absolute path).
    makefile_list: tuple[str, ...]
    rules: Mapping[str, Rule]
    variables: Mapping[str, Variable]

    def recipes(self) -> "dict[str, list[str]]":
        """{target: recipe lines} for every block of `# Files`, as
        :func:`parse_recipes` gives them."""
        return {name: list(rule.recipe) for name, rule in self.rules.items()}

    def sources(self) -> "list[Path]":
        """The makefiles as absolute paths, in reading order."""
        out: "list[Path]" = []
        for name in self.makefile_list:
            p = Path(name)
            p = p if p.is_absolute() else self.root / p
            if p not in out:
                out.append(p)
        return out


# --- parsing make's database (PURE) ------------------------------------------

def _files_section(db: str) -> str:
    parts = ("\n" + db).split("\n" + _SEC_FILES + "\n", 1)
    if len(parts) != 2:
        raise MakefileReadError(
            f"make's database has no {_SEC_FILES!r} section; nothing was read "
            f"(make renamed its section header, or this is not its database)")
    return parts[1]


def parse_rules(db: str) -> "dict[str, Rule]":
    """{target: Rule} from the `# Files` section of `make --print-data-base`. PURE.

    A block names its targets on its first line of the form `names: prereqs`;
    the TAB-indented lines are its recipe. A target named in two blocks keeps
    the last (make prints each target once; a double-colon rule prints one
    block per rule)."""
    out: "dict[str, Rule]" = {}
    for para in _files_section(db).split("\n\n"):
        lines = para.splitlines()
        rule = next((ln for ln in lines if _RULE_LINE.match(ln)), None)
        if rule is None:
            continue
        names, _, rest = rule.partition(":")
        rest = rest.lstrip(":")
        normal, _, order_only = rest.partition("|")
        src = next((m for m in (_RECIPE_FROM.match(ln) for ln in lines) if m), None)
        for name in names.split():
            out[name] = Rule(
                target=name,
                prerequisites=tuple(normal.split()),
                order_only=tuple(order_only.split()),
                recipe=tuple(ln[1:] for ln in lines if ln.startswith("\t")),
                recipe_from=(src.group("file"), int(src.group("line"))) if src else None,
                phony=_PHONY_MARK in lines,
                is_target=_NOT_A_TARGET not in lines)
    return out


def parse_recipes(db: str) -> "dict[str, list[str]]":
    """{target: recipe lines} from `make --print-data-base`. PURE."""
    return {name: list(rule.recipe) for name, rule in parse_rules(db).items()}


def parse_variables(db: str) -> "dict[str, Variable]":
    """{name: Variable} from the `# Variables` section. PURE."""
    head = ("\n" + db).split("\n" + _SEC_VARIABLES + "\n", 1)
    if len(head) != 2:
        raise MakefileReadError(f"make's database has no {_SEC_VARIABLES!r} section; nothing was read")
    body = head[1].split("\n# Pattern-specific Variable Values", 1)[0]
    out: "dict[str, Variable]" = {}
    origin, source = "", None
    lines = iter(body.splitlines())
    for ln in lines:
        m = _VAR_ORIGIN.match(ln)
        if m:
            origin = m.group("origin")
            source = (m.group("file"), int(m.group("line"))) if m.group("file") else None
            continue
        if ln.startswith("define "):
            name, value = ln[len("define "):].strip(), []
            for inner in lines:
                if inner == "endef":
                    break
                value.append(inner)
            out[name] = Variable(name, "\n".join(value), "recursive", origin, source)
        else:
            v = _VAR_LINE.match(ln)
            if v is None:
                continue
            flavor = "recursive" if v.group("op") == "=" else "simple"
            out[v.group("name")] = Variable(v.group("name"), v.group("value"), flavor,
                                            origin, source)
        origin, source = "", None
    return out


def parse_database(db: str, root: Path) -> MakeDatabase:
    """The whole answer from one database text. PURE."""
    variables = parse_variables(db)
    listed = variables.get("MAKEFILE_LIST")
    if listed is None:
        raise MakefileReadError("make's database has no MAKEFILE_LIST; the makefiles it read are unknown")
    rules = {k: v for k, v in parse_rules(db).items() if k != _GOAL}
    return MakeDatabase(root=root, raw=db, makefile_list=tuple(listed.value.split()),
                        rules=rules, variables=variables)


# --- asking make -------------------------------------------------------------

def _root(root: "Path | str | None") -> Path:
    return (Path(root) if root is not None else REPO_ROOT).resolve()


def _make_env() -> "dict[str, str]":
    env = {k: v for k, v in os.environ.items() if k not in _INHERITED}
    env["LC_ALL"] = "C"
    return env


#: root -> (fingerprint of the makefiles read, the answer)
_CACHE: "dict[Path, tuple[tuple[tuple[Path, str], ...], MakeDatabase]]" = {}


def _fingerprint(paths: "list[Path]") -> "tuple[tuple[Path, str], ...]":
    out = []
    for p in paths:
        try:
            out.append((p, hashlib.sha256(p.read_bytes()).hexdigest()))
        except OSError:
            out.append((p, ""))
    return tuple(out)


def _database(root: Path) -> MakeDatabase:
    """The cached answer while no makefile it read has changed, else a new one."""
    hit = _CACHE.get(root)
    if hit is not None and _fingerprint([p for p, _ in hit[0]]) == hit[0]:
        return hit[1]
    db = _ask_make(root)
    _CACHE[root] = (_fingerprint(db.sources()), db)
    return db


def _ask_make(root: Path) -> MakeDatabase:
    if not (root / MAKEFILE).is_file():
        raise MakefileReadError(f"{root} has no {MAKEFILE}; there is no rule database to read")
    make = shutil.which("make")
    if make is None:
        raise MakeUnavailable(
            f"`make` is not on PATH, so the files {root / MAKEFILE} includes and its rules "
            f"cannot be known. Nothing was read; this is not an empty Makefile. Install GNU "
            f"make (every CI runner and the dev container have it).")
    cmd = [make, "--no-print-directory", "--print-data-base", "--question",
           "--file", MAKEFILE, f"--eval={_GOAL}:", _GOAL]
    try:
        proc = subprocess.run(cmd, cwd=root, capture_output=True, env=_make_env(),
                              check=False, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MakefileReadError(f"make could not be run for {root}: {exc}") from exc
    out = proc.stdout.decode("utf-8", errors="replace")
    # `--question` exits 1 for "would need remaking"; 2 is make's own error.
    if proc.returncode not in (0, 1):
        raise MakefileReadError(
            f"make exited {proc.returncode} reading {root / MAKEFILE}; nothing was read. "
            f"What make said:\n  {proc.stderr.decode('utf-8', errors='replace').strip()}")
    return parse_database(out, root)


def database(root: "Path | str | None" = None) -> MakeDatabase:
    """make's database for the tree at `root` (this repo by default). Cached."""
    return _database(_root(root))


def clear_cache() -> None:
    """Forget every tree's answer."""
    _CACHE.clear()


def has_makefile(root: "Path | str | None" = None) -> bool:
    """Whether the tree has a root Makefile at all."""
    return (_root(root) / MAKEFILE).is_file()


def sources(root: "Path | str | None" = None, *, missing_ok: bool = False) -> "list[Path]":
    """The makefiles make reads for the tree, absolute, in reading order.

    No root Makefile: FileNotFoundError, or [] with `missing_ok` (a caller that
    treats "no Makefile" as "nothing to check")."""
    r = _root(root)
    if not (r / MAKEFILE).is_file():
        if missing_ok:
            return []
        raise FileNotFoundError(r / MAKEFILE)
    return database(r).sources()


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def lines(root: "Path | str | None" = None, *, missing_ok: bool = False,
          errors: str = "strict") -> Iterator[SourceLine]:
    """Every line of every makefile make reads, in reading order, with the
    file and line number it sits at (for a message that points at it).
    `errors` is how undecodable bytes are read (as in `Path.read_text`)."""
    r = _root(root)
    for path in sources(r, missing_ok=missing_ok):
        rel = _rel(path, r)
        for n, ln in enumerate(path.read_text(encoding="utf-8", errors=errors).splitlines(), 1):
            yield SourceLine(rel, n, ln)


def text(root: "Path | str | None" = None, *, missing_ok: bool = False,
         errors: str = "strict") -> str:
    """The text of every makefile make reads, joined in reading order.

    With only the root Makefile this is exactly its text. A file that does
    not end in a newline gets one before the next file starts, so
    `text().splitlines()` is the files' lines one after another."""
    parts = [p.read_text(encoding="utf-8", errors=errors)
             for p in sources(root, missing_ok=missing_ok)]
    return "".join(t if (i == len(parts) - 1 or t.endswith("\n")) else t + "\n"
                   for i, t in enumerate(parts))


def recipes(root: "Path | str | None" = None) -> "dict[str, list[str]]":
    """{target: recipe lines} of the tree's rule database. Cached."""
    return database(root).recipes()


def rules(root: "Path | str | None" = None) -> "Mapping[str, Rule]":
    """{target: Rule} of the tree's rule database. Cached."""
    return database(root).rules


def variables(root: "Path | str | None" = None) -> "Mapping[str, Variable]":
    """{name: Variable} of the tree's rule database. Cached."""
    return database(root).variables
