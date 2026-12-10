"""Every parser a tool under ``scripts/tools`` builds refuses abbreviated
long flags (#4056).

WHAT THIS GATE IS FOR
---------------------
argparse takes any unambiguous prefix of a long flag as that flag by default
(``allow_abbrev``). A tool that judges its own flags from ``sys.argv`` then
reads a different word than the parser bound: ``waveform_score --redac``
turned ``--redact`` on while its "is ``--redact`` given" check said no, and
the argparse error printed the caller's report path — the very thing
``--redact`` exists to keep in. ``_lib_exitcodes.ToolArgumentParser`` is the
one parser class; it refuses prefixes and cannot be told otherwise.

Population: every ``.py`` file of the repository under ``scripts/tools/``
(tracked, or new and not ignored — ``test_raw_write_sinks_are_listed
.population``).

THE SHAPES (per file, AST)
--------------------------
* ``call``: ``argparse.ArgumentParser(…)`` under any module alias, or a name
  bound by ``from argparse import ArgumentParser [as X]`` called.
* ``subclass``: a class whose base is either of those.
* ``parser_class``: either of those given as ``parser_class=`` (what
  ``add_subparsers`` builds its sub-command parsers from).

``LISTED`` holds the sites that may stay, each with a count and a reason;
EXACT both ways — an unlisted site is red, and so is an entry the scan no
longer finds (or finds a different number of times).

WHAT IT DOES NOT SEE
--------------------
* A parser class reached through ``getattr``, ``importlib`` or an assignment
  (``P = argparse.ArgumentParser``) — the call through ``P`` is not read.
* Code outside ``scripts/tools`` (``scripts/ops``, ``scripts/dx``,
  ``scripts/session-guards``): repository tooling, not the operator tools;
  not in this gate's population.
"""
from __future__ import annotations

import argparse
import ast
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS = REPO_ROOT / "scripts" / "tools"
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(TOOLS))

import test_raw_write_sinks_are_listed as _sinks  # noqa: E402  (population)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402


def parser_sites(source: str) -> Counter[str]:
    """``{shape: count}`` of the stock-parser sites in *source*."""
    tree = ast.parse(source)
    aliases = {a.asname or a.name for node in ast.walk(tree)
               if isinstance(node, ast.ImportFrom) and node.module == "argparse"
               for a in node.names if a.name == "ArgumentParser"}

    def stock(node: ast.AST) -> bool:
        return ((isinstance(node, ast.Attribute) and node.attr == "ArgumentParser")
                or (isinstance(node, ast.Name) and node.id in aliases))

    found: Counter[str] = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if stock(node.func):
                found["call"] += 1
            found["parser_class"] += sum(
                1 for kw in node.keywords
                if kw.arg == "parser_class" and stock(kw.value))
        elif isinstance(node, ast.ClassDef):
            found["subclass"] += sum(1 for base in node.bases if stock(base))
    return +found


def population() -> list[str]:
    return [rel for rel in _sinks.population() if rel.startswith("scripts/tools/")]


def scan_tree() -> dict[str, Counter[str]]:
    return {rel: sites for rel in population()
            if (sites := parser_sites((REPO_ROOT / rel).read_text(encoding="utf-8")))}


LISTED: dict[str, dict[str, tuple[int, str]]] = {
    "scripts/tools/_lib_exitcodes.py": {
        "subclass": (1, "ToolArgumentParser itself: the one class every tool "
                        "parser is built from"),
    },
}


def test_every_stock_parser_site_is_listed():
    scanned = scan_tree()
    want = {rel: Counter({shape: n for shape, (n, _why) in shapes.items()})
            for rel, shapes in LISTED.items()}
    problems = []
    for rel in sorted(set(scanned) | set(want)):
        got, exp = scanned.get(rel, Counter()), want.get(rel, Counter())
        for shape in sorted(set(got) | set(exp)):
            if got[shape] > exp[shape]:
                problems.append(f"{rel}: {got[shape] - exp[shape]} unlisted `{shape}` "
                                f"site(s) — build it from _lib_exitcodes.ToolArgumentParser")
            elif got[shape] < exp[shape]:
                problems.append(f"{rel}: LISTED says {exp[shape]} `{shape}` site(s), "
                                f"the scan finds {got[shape]} — shrink the entry")
    assert not problems, "\n".join(problems)


def test_every_entry_has_a_reason():
    empty = [f"{rel} {shape}" for rel, shapes in LISTED.items()
             for shape, (_n, why) in shapes.items() if not why.strip()]
    assert not empty, empty


def test_the_population_is_not_empty():
    # A population that came back empty would make the gate pass on nothing.
    assert len(population()) > 100


@pytest.mark.parametrize("code,shape", [
    ("import argparse\nargparse.ArgumentParser()\n", "call"),
    ("import argparse as ap\nap.ArgumentParser(prog='x')\n", "call"),
    ("from argparse import ArgumentParser as AP\nAP()\n", "call"),
    ("import argparse\nclass P(argparse.ArgumentParser):\n    pass\n", "subclass"),
    ("import argparse\np = X()\np.add_subparsers(parser_class=argparse.ArgumentParser)\n",
     "parser_class"),
])
def test_the_scan_sees(code, shape):
    assert parser_sites(code) == Counter({shape: 1})


def test_annotations_and_attribute_reads_are_not_sites():
    code = ("import argparse\n"
            "def f(p: argparse.ArgumentParser) -> argparse.ArgumentParser:\n"
            "    return argparse.ArgumentParser.parse_args\n")
    assert parser_sites(code) == Counter()


# -- the class itself --------------------------------------------------------

def _parser() -> ToolArgumentParser:
    p = ToolArgumentParser(prog="t")
    p.add_argument("--redact", action="store_true")
    return p


def test_a_prefix_is_not_the_flag():
    with pytest.raises(SystemExit) as exc:
        _parser().parse_args(["--red"])
    assert exc.value.code == 2


def test_the_full_flag_still_parses():
    assert _parser().parse_args(["--redact"]).redact is True


def test_a_subcommand_parser_refuses_prefixes_too():
    p = ToolArgumentParser(prog="t")
    sub = p.add_subparsers(dest="cmd")
    child = sub.add_parser("run")
    child.add_argument("--output")
    assert isinstance(child, ToolArgumentParser)
    with pytest.raises(SystemExit) as exc:
        p.parse_args(["run", "--out", "x"])
    assert exc.value.code == 2


def test_allow_abbrev_cannot_be_turned_on():
    with pytest.raises(TypeError, match="allow_abbrev"):
        ToolArgumentParser(allow_abbrev=True)


def test_it_is_an_argparse_parser():
    # The CLI-contract lints capture parsers by patching
    # argparse.ArgumentParser.parse_args; that only reaches a subclass.
    assert issubclass(ToolArgumentParser, argparse.ArgumentParser)


# -- the reported case (#4056) ------------------------------------------------

def _waveform_score(*argv: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONUNBUFFERED"}
    return subprocess.run(
        [sys.executable, str(TOOLS / "dx" / "waveform_score.py"), *argv],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=60,
        check=False)


@pytest.mark.parametrize("prefix", ["--red", "--redac"])
def test_a_redact_prefix_does_not_print_the_callers_path(prefix):
    secret = "/secret/TENANTNAME/x"
    r = _waveform_score("r.json", "--tolerances", "t.yaml", prefix, "--bogus", secret)
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert "TENANTNAME" not in r.stdout + r.stderr, r.stderr


def test_a_redact_prefix_alone_is_an_unrecognised_argument():
    # Before #4056 `--red` turned --redact on; now it is not the flag.
    r = _waveform_score("r.json", "--tolerances", "t.yaml", "--red")
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert "ERR_ARGS" in r.stderr, r.stderr
