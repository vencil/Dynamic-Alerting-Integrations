#!/usr/bin/env python3
"""check_lint_toolchain_fit.py — meta-lint: stop reinventing ESLint/stylelint.

Why this exists (#444 follow-up, user directive: "盡量自動化的偵測")
------------------------------------------------------------------
The repo accumulated ~10 DIY Python lints that parse JS/JSX/CSS *content*
(hardcoded hex, i18n strings, module syntax, …). Per lint-policy.md §7, a lint
whose TARGET is JS/JSX/TSX/CSS should default to an ESLint/stylelint rule —
those engines already have a parser, autofix, editor integration, and a rule
ecosystem. A hand-rolled regex scanner is a reinvented wheel: more code, no
autofix, brittle parsing.

A checklist in a doc is not enforcement — authors forget. This meta-lint makes
the decision gate *automated*: it scans the lint directory and FAILS when a
lint file targets JS-toolchain-reachable content unless lint-exemptions.toml
grandfathers it: an entry with ``lint = "lint-toolchain-fit"`` and the lint's
path, without ``match`` (``whole_file=True``: the finding is the file), whose
reason says why. A reason starting ``Migratable=YES`` marks one that could move
to ESLint someday (lint-policy.md §8).

To add a NEW lint that parses JS/JSX/CSS you must either:
  (a) implement it as an ESLint/stylelint rule instead (preferred), OR
  (b) add such an entry with a reason ESLint/stylelint genuinely can't cover
      (e.g. cross-file registry parity, bilingual semantics, a container build
      the engines can't see).

An entry whose lint no longer matches the detector excuses nothing and is
reported stale (rc 1), as is one whose file is gone (check_lint_exemptions.py).
Exit: 0 ok / 1 unjustified lint or stale entry / 2 lint dir missing or
lint-exemptions.toml unreadable or invalid.

Lint class (lint-policy.md §2): (b) convention — fail = policy violation.
Scan scope: full-scan of scripts/tools/lint/ (the population is tiny + the
signal is "a new file appeared", so diff-only adds no value here).

Known limitation (acceptable trade-off, flagged by external review): the
detector keys on glob/rglob("*.jsx") — the overwhelmingly common idiom. A lint
written with os.walk()/os.scandir() + `if name.endswith(".jsx")` would slip
through. We deliberately do NOT widen the regex to cover that: matching bare
`.endswith(".jsx")` reintroduces the false-positive trap (any path-suffix check
trips it), and chasing every traversal idiom would mean reinventing a Python AST
analyzer to catch reinvented JS linters — the same self-own this gate exists to
prevent. This is a tripwire for the common path, not an airtight proof; the
escape hatch is known and accepted. If os.walk-based DIY lints ever show up in
practice, revisit then (improve-when-needed), not pre-emptively.

Usage:
    python3 scripts/tools/lint/check_lint_toolchain_fit.py [--ci]
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lint_exemptions import ExemptionFileError, LintExemptions, stale_message  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
LINT_DIR = REPO_ROOT / "scripts" / "tools" / "lint"

# A lint "targets JS-toolchain content" — the ESLint/stylelint-shaped signal —
# if it GLOBS a directory for JS/JSX/CSS files (i.e. walks the source tree to
# scan their content). Deliberately NARROW to avoid the meta-lint's own
# false-positive trap: we do NOT match bare filename mentions, `.ts`/`.js`
# (too ubiquitous in tool strings), or version/orchestration utilities that
# merely reference a path. Only directory-content scanning counts.
_TARGET_EXT_RE = re.compile(
    r"""(?x)
    (?:glob|rglob)\s*\(\s*          # .glob( / .rglob(
    (?:f?['"])                      # opening quote (optionally f-string)
    [^'"]*\*?\.(?:jsx|tsx|css|scss) # a glob ending in *.jsx / *.tsx / *.css / *.scss
    """
)

# This meta-lint itself contains the extension regex above → would self-flag.
_SELF = "check_lint_toolchain_fit.py"


def _scanned(lint_dir: Path) -> list[Path]:
    """The lint files this meta-lint reads: every public *.py but itself."""
    return [py for py in sorted(lint_dir.glob("*.py"))
            if py.name != _SELF and not py.name.startswith("_")]


def _rel(py: Path) -> str:
    return f"scripts/tools/lint/{py.name}"


def in_exemption_scope(rel: str) -> bool:
    """A lint-exemptions.toml path this lint can report: a scanned lint file."""
    parent, _, name = rel.rpartition("/")
    return (parent == "scripts/tools/lint" and name.endswith(".py")
            and name != _SELF and not name.startswith("_"))


def targets_js_toolchain(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(_TARGET_EXT_RE.search(text))


def main(argv: list[str] | None = None) -> int:
    parser = ToolArgumentParser(
        description="Meta-lint: flag new DIY lints that should be ESLint/stylelint rules."
    )
    parser.add_argument("--ci", action="store_true",
                        help="exit 1 on violation (default also exits 1; flag kept for parity)")
    parser.add_argument("--list", action="store_true",
                        help="print every lint file the detector matches, then exit 0")
    # argv defaults to [] (not sys.argv) so importers/tests calling main() are
    # not handed pytest's own argv → argparse SystemExit(2).
    args = parser.parse_args([] if argv is None else argv)

    if not LINT_DIR.is_dir():
        print(f"ERROR: lint dir not found: {LINT_DIR}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        exemptions = LintExemptions("lint-toolchain-fit", scope="full", whole_file=True,
                                    root=REPO_ROOT)
    except ExemptionFileError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    scanned = _scanned(LINT_DIR)
    hits = [py for py in scanned if targets_js_toolchain(py)]

    if args.list:
        for py in hits:
            tag = "allowlisted" if exemptions.exempt(_rel(py)) else "UNJUSTIFIED"
            print(f"  [{tag}] {py.name}")
        return EXIT_OK

    offenders = [py.name for py in hits if not exemptions.exempt(_rel(py))]
    stale = exemptions.unmatched(_rel(py) for py in scanned)

    if not offenders and not stale:
        print(
            f"OK: {len(exemptions.used)} grandfathered JS-targeting lints; "
            f"no new un-justified reinvented-wheel lints."
        )
        return EXIT_OK

    if offenders:
        print("FAIL: new lint(s) parse JS/JSX/CSS content but are not justified:")
        for o in offenders:
            print(f"  - {o}")
        print(
            "\nPer lint-policy.md §7: a lint whose TARGET is JS/JSX/TSX/CSS should\n"
            "default to an ESLint/stylelint rule (parser + autofix + editor support\n"
            "already exist). Either implement it there, OR add an entry to\n"
            'lint-exemptions.toml (lint = "lint-toolchain-fit", the lint\'s path, no\n'
            "match) with a one-line reason ESLint/stylelint genuinely cannot cover."
        )
    if stale:
        print("\nFAIL: " + stale_message(stale))
    return EXIT_VIOLATION


def _cli() -> int:
    """The process entry: `main` with the command line (`main()` alone
    parses no arguments, for importers and tests)."""
    return main(sys.argv[1:])


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(_cli)
