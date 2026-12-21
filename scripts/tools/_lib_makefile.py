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

- the goal is a target defined on the command line (`--eval`) with an EMPTY
  recipe of its own and no prerequisite. Having a recipe, it needs no rule
  of the Makefile: a match-anything rule (`%:` / `%::`) is not looked for to
  make it (a goal with no recipe was made by one, `+` lines included, which
  `--question` does not hold back), and `--question` runs no recipe of the
  goal's;
- ⚠️ reading a makefile still EXPANDS its immediate assignments, so every
  `VAR := $(shell …)` in it runs. Today that is two read-only commands
  (`scripts/ops/da_tools_go_binaries.sh --rows`, a `grep` of the chart's
  version), about 20 ms for the whole run, no docker, no network. A
  `$(shell …)` added to the Makefile runs here too: keep them read-only;
- make REMAKES a makefile it read that has a rule with a recipe (also through
  a pattern rule, and `.DEFAULT` for a missing `-include`), before and
  whatever the goal: no flag stops that. :func:`unsafe_rules` names every
  such rule, and a test holds this repo's list empty; a split into
  `make/*.mk` must not add one;
- `MAKEFLAGS` / `MAKEFILES` and the other variables a parent make passes down
  are dropped from the environment (a `make -n` above us would otherwise reach
  this run, and `MAKEFILES` adds makefiles), and `LC_ALL=C` keeps make's own
  markers (`# Files`, `recipe to execute`) in English.

A host without GNU make cannot answer at all: :class:`MakeUnavailable` is
raised, never an empty answer. An empty list of rules and a list nobody could
read look the same to a caller, and only one of them is good news.

Results are cached per root for the life of the process: make runs once per
tree, again only when the bytes of a makefile it read have changed (a test
that rewrites its fixture in place gets the new answer). ⚠️ What the
fingerprint does not see, so :func:`clear_cache` is the caller's to call:

- a file that appears later at a `-include`d path;
- a file a `$(shell …)` of the makefiles reads (its output is part of the
  answer, its bytes are not part of the fingerprint);
- an `include` whose file list comes from `$(wildcard …)` or from an
  environment variable: a new match, or a changed variable, changes which
  files make would read, but not the bytes of the files it read last time.

What the database parse does not tell apart (make prints them the same way):

- a blank line inside a recipe (a continued line that is empty) ends the
  block there: the lines after it are lost;
- a line of a multi-line `:=` value that starts with `#` reads as make's
  own comment: the value stops before it.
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

#: The goal make is asked to reach: defined with `--eval`, with an empty recipe.
_GOAL = "__lib_makefile_database__"

#: What a parent make passes down, and what adds makefiles of its own.
_INHERITED = ("MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKELEVEL", "MAKEFILES",
              "MAKEOVERRIDES", "MAKE_TERMOUT", "MAKE_TERMERR", "LANGUAGE")

_SEC_VARIABLES = "# Variables"
_SEC_FILES = "# Files"
_SEC_IMPLICIT = "# Implicit Rules"
_RULE_LINE = re.compile(r"^[^\s#][^:=]*:(?!=)")
#: What follows the colon of a target-specific variable (`ts: VAR := v`).
_TARGET_VAR = re.compile(r"^\s*[^\s:=]+\s*(?:::=|:::=|:=|\+=|\?=|!=|=)(?:\s|$)")
_RECIPE_MARK = re.compile(
    r"^#  recipe to execute \((?:from '(?P<file>[^']+)', line (?P<line>\d+)|built-in)\):$")
_PHONY_MARK = "#  Phony target (prerequisite of .PHONY)."
_VAR_ORIGIN = re.compile(
    r"^# (?P<origin>[a-z'][a-z' ]*?)(?: \(from '(?P<file>[^']+)', line (?P<line>\d+)\))?$")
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
    (`$(VAR)` and `$$` as written); a continued line indented with spaces is
    kept as written. `recipe_from` is the (file, line) make says the recipe
    came from, None for a rule without a recipe (and for a built-in one).

    A target of several double-colon rules (`t:: a` … `t:: b`) is ONE Rule:
    the recipes one after another in make's order, the prerequisites of all
    of them, `recipe_from` of the first. make runs each rule on its own; a
    reader that needs them apart reads :attr:`MakeDatabase.raw`."""
    target: str
    prerequisites: tuple[str, ...]
    order_only: tuple[str, ...]
    recipe: tuple[str, ...]
    recipe_from: "tuple[str, int] | None"
    phony: bool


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

def _section(db: str, header: str) -> str:
    parts = ("\n" + db).split("\n" + header + "\n", 1)
    if len(parts) != 2:
        raise MakefileReadError(
            f"make's database has no {header!r} section; nothing was read "
            f"(make renamed its section header, or this is not its database)")
    return parts[1]


def _files_section(db: str) -> str:
    return _section(db, _SEC_FILES)


def _rule_line(lines: "list[str]") -> "str | None":
    """The line of a block that names its targets: not a target-specific
    variable (`ts: VAR := v`), which make prints in the same block, after
    the origin comment every variable gets."""
    for i, ln in enumerate(lines):
        if not _RULE_LINE.match(ln):
            continue
        if i and _VAR_ORIGIN.match(lines[i - 1]):
            continue
        if _TARGET_VAR.match(ln.split(":", 1)[1].lstrip(":")):
            continue
        return ln
    return None


def _union(a: "tuple[str, ...]", b: "list[str]") -> "tuple[str, ...]":
    return a + tuple(x for x in b if x not in a)


def _blocks(section: str) -> "Iterator[tuple[Rule, bool]]":
    """(Rule, is it a double-colon rule) for each target of each block."""
    for para in section.split("\n\n"):
        lines = para.splitlines()
        rule = _rule_line(lines)
        if rule is None:
            continue
        names, _, rest = rule.partition(":")
        is_double = rest.startswith(":")
        rest = rest.lstrip(":")
        normal, _, order_only = rest.partition("|")
        at = next((i for i, ln in enumerate(lines) if _RECIPE_MARK.match(ln)), None)
        src = _RECIPE_MARK.match(lines[at]) if at is not None else None
        # The recipe is the end of the block: every line after the marker,
        # also a continued line make kept as written (indented with spaces).
        recipe = tuple(ln[1:] if ln.startswith("\t") else ln
                       for ln in (lines[at + 1:] if at is not None else []))
        recipe_from = (src.group("file"), int(src.group("line"))) if src and src.group("file") else None
        phony = _PHONY_MARK in lines
        for name in names.split():
            yield Rule(name, tuple(normal.split()), tuple(order_only.split()),
                       recipe, recipe_from, phony), is_double


def parse_rules(db: str) -> "dict[str, Rule]":
    """{target: Rule} from the `# Files` section of `make --print-data-base`. PURE.

    A block names its targets on its first line of the form `names: prereqs`
    that is not a target-specific variable; the lines after its `recipe to
    execute` marker are its recipe. make prints each target once, except a
    target of double-colon rules: one block per rule, joined here into one
    Rule (see :class:`Rule`)."""
    out: "dict[str, Rule]" = {}
    double: "set[str]" = set()
    for rule, is_double in _blocks(_files_section(db)):
        name, prev = rule.target, out.get(rule.target)
        if is_double and prev is not None and name in double:
            out[name] = Rule(name, _union(prev.prerequisites, list(rule.prerequisites)),
                             _union(prev.order_only, list(rule.order_only)),
                             prev.recipe + rule.recipe, prev.recipe_from or rule.recipe_from,
                             prev.phony or rule.phony)
            continue
        out[name] = rule
        (double.add if is_double else double.discard)(name)
    return out


def parse_pattern_rules(db: str) -> "list[Rule]":
    """Every rule of the `# Implicit Rules` section, in make's order. PURE.
    The `target` of each is its pattern; one pattern can have several rules
    (`%::` has a few built-in ones). Built-in rules have `recipe_from` None."""
    section = _section(db, _SEC_IMPLICIT).split("\n" + _SEC_FILES + "\n", 1)[0]
    return [rule for rule, _ in _blocks(section)]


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
    last: "str | None" = None  # the variable a value line without a name continues
    lines = iter(body.splitlines())
    for ln in lines:
        m = _VAR_ORIGIN.match(ln)
        if m:
            origin = m.group("origin")
            source = (m.group("file"), int(m.group("line"))) if m.group("file") else None
            last = None
            continue
        if last is not None and not ln.startswith("#"):
            # A `:=` value with newlines in it (`define V :=`): make prints the
            # rest of the value as it is, one line after the other.
            prev = out[last]
            out[last] = Variable(prev.name, prev.value + "\n" + ln, prev.flavor,
                                 prev.origin, prev.source)
            continue
        last = None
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
            last = v.group("name")
        origin, source = "", None
    return out


_DB_HEADER = "\n# Make data base, printed on "


def _last_database(db: str) -> str:
    """make prints its database again each time it restarts (after it remade
    a makefile it read): the last one is what it ended with."""
    parts = ("\n" + db).split(_DB_HEADER)
    return db if len(parts) <= 2 else _DB_HEADER.lstrip("\n") + parts[-1]


def parse_database(db: str, root: Path) -> MakeDatabase:
    """The whole answer from one database text (the last one, when make
    printed several). PURE."""
    db = _last_database(db)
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
           "--file", MAKEFILE, f"--eval={_GOAL}: ; @:", _GOAL]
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


def find_unsafe_rules(db: MakeDatabase) -> "list[str]":
    """The rules of the tree's makefiles that make would run while only
    READING the tree, one message each, sorted. PURE.

    - a match-anything rule (`%:` / `%::`) with a recipe: a candidate for any
      target make has no rule for;
    - a rule, explicit or a pattern, with a recipe whose target is a file make
      reads (`MAKEFILE_LIST`): make remakes it before anything else;
    - `.DEFAULT` with a recipe: make runs it for a `-include`d makefile that
      is missing.

    Built-in rules are not counted: they need a source file named after the
    makefile (`Makefile.c`, …) to apply."""
    read = list(dict.fromkeys(db.makefile_list))
    found: "list[str]" = []
    patterns = parse_pattern_rules(db.raw)
    default = [r for r in db.rules.values() if r.target == ".DEFAULT"]
    # A file make looked a rule up for prints the recipe it found as its own:
    # that is the pattern rule's (or .DEFAULT's), named once, as itself.
    borrowed = {r.recipe_from for r in patterns + default}
    explicit = [r for r in db.rules.values()
                if r.target != ".DEFAULT" and r.recipe_from not in borrowed]
    for rule in patterns + default + explicit:
        if rule.recipe_from is None or not rule.recipe:
            continue
        where = f"{rule.target} ({rule.recipe_from[0]}:{rule.recipe_from[1]})"
        if rule.target == "%":
            found.append(f"{where}: a match-anything rule with a recipe")
        elif rule.target == ".DEFAULT":
            found.append(f"{where}: runs for a missing -include'd makefile")
        else:
            hits = [mk for mk in read if _target_matches(rule.target, mk)]
            if hits:
                found.append(f"{where}: remakes {', '.join(hits)}, read by make")
    return sorted(found)


def _target_matches(target: str, name: str) -> bool:
    if "%" not in target:
        return target in (name, "./" + name)
    stem = ".+".join(re.escape(part) for part in target.split("%", 1))
    subject = name if "/" in target else name.rsplit("/", 1)[-1]
    return re.fullmatch(stem, subject) is not None


def unsafe_rules(root: "Path | str | None" = None) -> "list[str]":
    """:func:`find_unsafe_rules` for the tree at `root`. ⚠️ make has read the
    tree by the time this answers: it names what to remove, it prevents
    nothing."""
    return find_unsafe_rules(database(root))
