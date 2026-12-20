"""Unused code in the da-tools shipped set only goes down.

vulture (pinned in requirements/ci-constraints.txt) runs over the files the
da-tools image ships — its entrypoint plus the ``.py`` files of the computed
shipped set build.sh copies (`shipped_files()`) — and every finding is listed in ALLOWLIST
under a group that says why it is still there. The test is red when:

- vulture reports something the list does not name: delete it, or add
  ``<path> <kind> <name>`` under the group that says why it stays;
- the list names something vulture no longer reports: delete that line (the
  list only shrinks);
- ``[unused-import]`` is not exactly the reported unused imports.

The other groups' reasons are not checked. An entry is (repo-relative path,
vulture's kind word, name) — never a line number, so moving code does not
churn the list. The same name reported twice in one file (e.g. a variable
assigned in four branches) is one entry.

Why the shipped set and not the repo: vulture is a whole-program name match,
so a name a repo-only lint tool or a test still calls counts as unused here.
That is the point: it is dead weight in the image. ``[repo-tool-only]`` and
``[test-only]`` say which of those has a caller outside the image.

Why ``--min-confidence 60`` (vulture's default): at 80/90 vulture only
reports unused imports, fixed-signature parameters and unreachable code (4
findings on the day this was written), which would leave every unused
function, class and constant out of the ratchet. At 60 it reports those too;
the false positives it brings (protocol methods, fields read through
``asdict()``) are few and stable by name, so they are listed, not filtered.
Unused imports come out of the same run (vulture rates them 90%).

A vulture line this file cannot parse fails the test rather than being
dropped. vulture other than the pinned version fails too: another version
may report a different set.

The repo-wide run (#5021 PR-5b): the same ratchet over every repo-owned
Python file (tracked ``.py`` outside ``testdata/`` / ``fixtures/``), against
``repo_deadcode_allowlist.txt``. It answers the other question — what nothing
in the repo uses at all — so there a test is a caller. pytest's own entry
points (``@pytest.fixture``, ``@pytest.hookimpl``, ``pytest_*``) are passed to
vulture as ignored rather than listed; ``[fixed-signature]`` holds parameters
whose name the caller fixes (a fixture requested for its side effect, a
parametrize column).

No vulture → skip; VIBE_REQUIRE_VULTURE=1 (CI's python-tests-run, which
installs it) fails instead.
"""
from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from _tree import repo_files

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "scripts" / "tools"
ENTRYPOINT = REPO_ROOT / "components" / "da-tools" / "app" / "entrypoint.py"
CONSTRAINTS = REPO_ROOT / "requirements" / "ci-constraints.txt"
ALLOWLIST = Path(__file__).resolve().parent / "datools_deadcode_allowlist.txt"
REPO_ALLOWLIST = Path(__file__).resolve().parent / "repo_deadcode_allowlist.txt"

MIN_CONFIDENCE = 60
IMPORT_GROUP = "unused-import"
GROUPS = ("false-positive", "record-field", "repo-tool-only", "test-only", "unused",
          "fixed-signature", IMPORT_GROUP)
KINDS = ("attribute", "class", "function", "import", "method", "property", "variable")

_GROUP_RE = re.compile(r"^\[([a-z-]+)\]\s+\S")
_ENTRY_RE = re.compile(r"^(\S+) (\S+) (\S+)$")
_FINDING_RE = re.compile(r"^(\S+?):\d+: unused (\w+) '([^']+)' \(\d+% confidence")

_REQUIRE = os.environ.get("VIBE_REQUIRE_VULTURE") == "1"
_TIMEOUT = 600

Key = tuple[str, str, str]


def shipped_files() -> list[Path]:
    """The Python files the da-tools image ships: the entrypoint plus the
    ``.py`` files of the shipped set build.sh copies
    (``scripts/tools/lint/_shipped_set.py``, never a copy of it)."""
    # scripts/tools/lint is on sys.path through tests/conftest.py; taking it
    # off here would break the next call in the same process.
    from _shipped_set import compute_tree
    return [ENTRYPOINT, *(REPO_ROOT / p for p in compute_tree().python)]


def parse_allowlist(text: str) -> dict[Key, str]:
    """(path, kind, name) → group. Raises ValueError on a malformed line, an
    unknown group or kind, an entry before any group, or a duplicate entry."""
    out: dict[Key, str] = {}
    group = None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _GROUP_RE.match(line)
        if m:
            group = m.group(1)
            if group not in GROUPS:
                raise ValueError(f"line {n}: unknown group [{group}] (known: {', '.join(GROUPS)})")
            continue
        m = _ENTRY_RE.match(line)
        if not m:
            raise ValueError(f"line {n}: expected `[group] reason` or `<path> <kind> <name>`, got {raw!r}")
        if group is None:
            raise ValueError(f"line {n}: entry before any `[group] reason` line")
        key = (m.group(1), m.group(2), m.group(3))
        if key[1] not in KINDS:
            raise ValueError(f"line {n}: unknown kind {key[1]!r} (known: {', '.join(KINDS)})")
        if key in out:
            raise ValueError(f"line {n}: duplicate entry {' '.join(key)}")
        out[key] = group
    return out


def parse_vulture(stdout: str) -> set[Key]:
    """vulture's report → (path, kind, name). Raises ValueError on a line it
    cannot read, so nothing vulture says is silently dropped."""
    out: set[Key] = set()
    for raw in stdout.splitlines():
        if not raw.strip():
            continue
        m = _FINDING_RE.match(raw)
        if not m:
            raise ValueError(f"unparsed vulture line: {raw!r}")
        out.add((m.group(1), m.group(2), m.group(3)))
    return out


def _pinned_vulture() -> str:
    for line in CONSTRAINTS.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^vulture==(\S+)", line.strip())
        if m:
            return m.group(1)
    raise AssertionError(f"{CONSTRAINTS.relative_to(REPO_ROOT)} does not pin vulture")


def test_shipped_set_is_what_build_sh_copies():
    files = shipped_files()
    assert len(files) > 10, files
    missing = [str(p.relative_to(REPO_ROOT)) for p in files if not p.is_file()]
    assert not missing, f"the shipped set names files that do not exist: {missing}"


def test_allowlist_parses():
    parse_allowlist(ALLOWLIST.read_text(encoding="utf-8"))


@pytest.mark.parametrize("text, why", [
    ("a.py function f\n", "entry before any"),
    ("[nope] reason\na.py function f\n", "unknown group"),
    ("[unused] reason\na.py function f\na.py function f\n", "duplicate"),
    ("[unused] reason\na.py function\n", "expected"),
    ("[unused] reason\na.py func f\n", "unknown kind"),
])
def test_allowlist_parser_refuses(text, why):
    with pytest.raises(ValueError, match=why):
        parse_allowlist(text)


def test_vulture_parser_refuses_a_line_it_cannot_read():
    assert parse_vulture("a.py:3: unused function 'f' (60% confidence)\n") == {("a.py", "function", "f")}
    with pytest.raises(ValueError, match="unparsed"):
        parse_vulture("a.py:3: unreachable code after 'return' (100% confidence)\n")


_VULTURE_FROM_STDIN = (
    "import sys; from vulture.core import main; "
    "sys.argv = ['vulture', *sys.argv[1:], *sys.stdin.read().splitlines()]; main()")


def _vulture(files: list[str], *extra: str) -> set[Key]:
    """Run the pinned vulture over ``files`` (repo-relative) → its findings.
    Skips when vulture is absent (fails under VIBE_REQUIRE_VULTURE=1)."""
    if importlib.util.find_spec("vulture") is None:
        assert not _REQUIRE, "VIBE_REQUIRE_VULTURE=1 but vulture is not installed"
        pytest.skip("vulture not installed (set VIBE_REQUIRE_VULTURE=1 to fail instead)")
    want = _pinned_vulture()
    have = importlib.metadata.version("vulture")
    assert have == want, (
        f"vulture {have} is installed, the list was taken with {want}: "
        f"pip install vulture=={want} -c requirements/ci-constraints.txt")
    # The paths go on stdin, not argv: the repo-wide pass names over a
    # thousand files, past Windows' 32767-character command line. One vulture
    # run sees them all — chunking would hide a name used only across chunks.
    proc = subprocess.run(
        [sys.executable, "-c", _VULTURE_FROM_STDIN, "--min-confidence",
         str(MIN_CONFIDENCE), *extra],
        input="\n".join(files), cwd=REPO_ROOT, capture_output=True, text=True,
        encoding="utf-8", timeout=_TIMEOUT)
    # 0: nothing found, 3: dead code found; anything else is vulture failing.
    assert proc.returncode in (0, 3), f"vulture exited {proc.returncode}:\n{proc.stderr}"
    return parse_vulture(proc.stdout)


def _ratchet_problems(found: set[Key], allowlist: Path, scope: str) -> list[str]:
    allowed = parse_allowlist(allowlist.read_text(encoding="utf-8"))
    rel_allow = allowlist.relative_to(REPO_ROOT)
    problems: list[str] = []
    new = sorted(found - allowed.keys())
    if new:
        problems.append(
            f"vulture reports unused code in {scope}, not in {rel_allow}:\n"
            + "".join(f"  {' '.join(k)}\n" for k in new)
            + "Delete each, or — if it must stay — add its line under the group that says why "
            "(a new reason is a new `[group] reason` line).")
    gone = sorted(allowed.keys() - found)
    if gone:
        problems.append(
            f"{rel_allow} names code vulture no longer reports (now used, or deleted):\n"
            + "".join(f"  {' '.join(k)}\n" for k in gone) + "Delete these lines: the list only shrinks.")
    for key in sorted(found & allowed.keys()):
        if (allowed[key] == IMPORT_GROUP) != (key[1] == "import"):
            problems.append(f"{' '.join(key)} is under [{allowed[key]}]: "
                            f"[{IMPORT_GROUP}] holds exactly the unused imports.")
    return problems


def test_vulture_matches_the_allowlist():
    files = [str(p.relative_to(REPO_ROOT)) for p in shipped_files()]
    # SHIPS_WITH is read by _shipped_set's AST walk, never by a name lookup,
    # so vulture would report every declaration of it as an unused variable.
    found = _vulture(files, "--ignore-names", "SHIPS_WITH")
    problems = _ratchet_problems(found, ALLOWLIST, "the da-tools shipped set")
    assert not problems, "\n\n".join(problems)


def repo_python_files() -> list[str]:
    """Every repo-owned Python file: tracked ``.py`` outside fixture data
    (a ``testdata`` / ``fixtures`` directory holds inputs, not code)."""
    return sorted(
        p.relative_to(REPO_ROOT).as_posix() for p in repo_files(".py")
        if not {"testdata", "fixtures"} & set(p.relative_to(REPO_ROOT).parts))


def test_repo_python_dead_code_matches_its_allowlist():
    """The same ratchet over ALL repo Python (#5021 PR-5b): here a name used
    anywhere in the repo — a test included — is used. What stays unused is in
    REPO_ALLOWLIST under the group that says why.

    pytest's own entry points are not dead code and are not listed one by one:
    a function under ``@pytest.fixture`` (also ``@<module>.fixture``) or
    ``@pytest.hookimpl`` is called by pytest, and so is any ``pytest_*`` hook.
    A fixture REQUESTED only for its side effect (a test parameter it never
    reads) is still reported; it is listed under [false-positive]."""
    files = repo_python_files()
    assert len(files) > 1000, len(files)  # anti-vacuity: the tree, not a corner of it
    found = _vulture(files, "--ignore-names", "SHIPS_WITH,pytest_*",
                     "--ignore-decorators", "@pytest.fixture,@*.fixture,@pytest.hookimpl")
    problems = _ratchet_problems(found, REPO_ALLOWLIST, "the repo's Python")
    assert not problems, "\n\n".join(problems)


def test_repo_allowlist_parses():
    parse_allowlist(REPO_ALLOWLIST.read_text(encoding="utf-8"))
