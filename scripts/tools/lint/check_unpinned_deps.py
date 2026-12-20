#!/usr/bin/env python3
"""check_unpinned_deps.py — block unpinned dependency-acquisition in CI/build.

Root cause chronicle
---------------------
`pip install <pkg>` / `go install <mod>@latest` with no version tracks
*latest* on every CI run. For behavior-affecting tools (test runner,
property-based generator, coverage, schema validation, the swag OpenAPI
generator) a new upstream release can silently drift test outcomes,
rename a health check, or flip a coverage gate — the "local green, CI
first-run red" version-drift class. It first bit us as the schemathesis
`filter_too_much` seed-flake (#1158): schemathesis was installed
unpinned, and even after pinning it the flake source (hypothesis) still
floated underneath. A sweep then found the same pattern across ~24 CI
install sites (pytest / hypothesis / mkdocs / swag / benchstat / ...).

Root solve = pin every CI/build/dev-container dependency to an SSOT
(`requirements/ci-constraints.txt` for pip via `-c`; explicit `@version`
for `go install`) so an upgrade is an explicit, reviewable PR — and this
gate so a NEW unpinned install can't silently reintroduce the drift.

What counts as pinned (NOT a violation)
  pip : the command carries `-r`/`--requirement` or `-c`/`--constraint`
        (a requirements/constraints file pins every package), OR every
        named package carries `==`/`@`. `--upgrade pip` is no exception:
        an unpinned pip floats like any other package.
  go  : `go install|run <mod>@<version>` where <version> is a real tag or
        pseudo-version — `@latest`/`@master`/`@main`/`@HEAD` flag, and so
        does a shell variable (`@${X}`, `@$X`): what it holds is not checked.
  npm : the installed package carries an explicit `@<version>` (a leading
        `@scope/` is a scope, not a version). `npm ci` / `npx` / bare
        `npm install` (package.json + lockfile) are fine.

Scope: .github/workflows/**, local composite actions
(.github/actions/*/action.y[a]ml), Makefile, .devcontainer/devcontainer.json,
and Dockerfiles. scripts/ops/*.sh are read for the go check only: a
build step CI or `make` runs through one (`gen_tenant_api_docs.sh` builds
swag with `go run …@<version>`) is a pin. Their pip/npm lines are not read
— they carry hint text that reads like installs (`echo "pip install …"`),
and the rest of scripts/** is out of scope — a documented boundary, not a
silent gap.

Exceptions: an accepted unpinned install is an entry for lint
``unpinned-deps`` in ``lint-exemptions.toml`` (docs/internal/lint-policy.md
§5): ``path`` the file, ``match`` text unique in it that is on the finding's
logical line. The whole tree is read every run, so an entry that excused
nothing fails it (stale), as does an unreadable exemption file (rc 2).

Usage
-----
  python3 scripts/tools/lint/check_unpinned_deps.py [--ci]

Exit codes (per scripts/tools/_lib_exitcodes.py):
  0  no unpinned install found (or advisory run without --ci)
  1  at least one unpinned install or stale exemption found (--ci)
  2  caller error (repo layout missing, exemption file unreadable)
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import List, NamedTuple, Optional

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
try:
    from _lib_compat import try_utf8_stdout  # noqa: E402
except Exception:  # pragma: no cover - compat shim optional
    def try_utf8_stdout() -> None:  # type: ignore
        pass
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_compat import require_project_root  # noqa: E402  (#2852)
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)
sys.path.insert(0, _THIS_DIR)
from _lint_exemptions import ExemptionFileError, LintExemptions, stale_message  # noqa: E402

_SKIP_DIRS = {".git", "node_modules", ".claude", "site", "__pycache__",
              ".mypy_cache", ".pytest_cache", "vendor"}

_PIP_RE = re.compile(r"\b(?:pip[0-9]?|python[0-9]?\s+-m\s+pip)\s+install\b(?P<rest>.*)")
_GO_RE = re.compile(
    r"\bgo\s+(?P<verb>install|run)\s+[\"']?(?P<mod>[^\s\"'@]+)"
    r"@(?P<ver>(?:latest|master|main|HEAD)\b|\$[{\w][^\s\"']*)")
#: Files read for the go check alone (see the module docstring).
_GO_ONLY_GLOBS = ("scripts/ops/*.sh",)
_NPM_RE = re.compile(r"\bnpm\s+(?:install|i|add)\b(?P<rest>.*)")
_SHELL_BREAK = re.compile(r"(&&|\|\||;|\|)")
# Segment splitter used to isolate EACH command on a chained line, so a
# second `&& pip install bar` after a pinned first install can't hide.
_SEGMENT_SPLIT = re.compile(r"&&|\|\||;|\|")


class Finding(NamedTuple):
    file: str
    lineno: int
    kind: str
    detail: str
    line: str


def _repo_root() -> Path:
    """This tree's root, never an enclosing project's (#2852)."""
    return require_project_root(_THIS_DIR)


def _target_files(root: Path) -> List[Path]:
    out: List[Path] = []
    wf = root / ".github" / "workflows"
    if wf.is_dir():
        out += sorted(wf.glob("*.yml")) + sorted(wf.glob("*.yaml"))
    # Local composite actions run their `run:` steps inside those workflows.
    acts = root / ".github" / "actions"
    if acts.is_dir():
        out += sorted(acts.glob("*/action.yml")) + sorted(acts.glob("*/action.yaml"))
    # The Makefile and every file it includes, as make reads them (#5021).
    out += _lib_makefile.sources(root, missing_ok=True)
    p = root / ".devcontainer" / "devcontainer.json"
    if p.is_file():
        out.append(p)
    # Dockerfiles anywhere in the tree (skip vendored / worktree dirs).
    for cur, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for fn in files:
            if fn == "Dockerfile" or fn.endswith(".Dockerfile"):
                out.append(Path(cur) / fn)
    for pattern in _GO_ONLY_GLOBS:
        out += sorted(root.glob(pattern))
    return out


def _go_only(rel: str) -> bool:
    return any(Path(rel).match(p) for p in _GO_ONLY_GLOBS)


def _first_command(rest: str) -> str:
    """The segment up to the next shell operator, minus a trailing #comment.

    A trailing unquoted shell comment (`pip install foo==1.0  # pin for X`)
    must not have its `# pin for X` tokenized as packages — that would
    false-flag a correctly pinned install. Split on whitespace-then-`#`, so
    a `#egg=…`/`#fragment` with no preceding space (a VCS URL) is preserved.
    """
    seg = _SHELL_BREAK.split(rest, maxsplit=1)[0]
    return re.split(r"\s#", seg, maxsplit=1)[0]


def _pip_unpinned(rest: str) -> List[str]:
    """Return the unpinned package tokens in a `pip install <rest>` command."""
    seg = _first_command(rest)
    toks = seg.split()
    lowered = {t.split("=", 1)[0] for t in toks}
    if lowered & {"-r", "--requirement", "-c", "--constraint"}:
        return []  # a requirements/constraints file pins everything installed
    unpinned: List[str] = []
    for t in toks:
        if t.startswith("-") or "/" in t or t in ("\\",):
            continue
        name = t.strip("'\"")
        if not name:
            continue
        if "==" in name or "@" in name:
            continue
        unpinned.append(name)
    return unpinned


def _npm_unpinned(rest: str) -> List[str]:
    seg = _first_command(rest).strip()
    toks = seg.split()
    # bare `npm install` / `npm ci` (no positional package) → uses lockfile.
    pkgs = []
    for t in toks:
        if t.startswith("-"):
            continue
        pkgs.append(t)
    unpinned = []
    for p in pkgs:
        body = p[1:] if p.startswith("@") else p  # drop leading @scope marker
        if "@" in body:
            continue  # carries an explicit @version
        unpinned.append(p)
    return unpinned


def _logical_lines(text: str):
    """Yield (lineno, logical_line), joining trailing-backslash continuations.

    `pip install requests \\`⏎`  -c requirements/ci-constraints.txt` is ONE
    shell command split across two physical lines; scanning them separately
    both misses packages on the continuation AND false-flags a correctly
    pinned install whose `-c`/`-r` lives on the next line. Join first.
    lineno is the FIRST physical line of the logical line.
    """
    raw = text.splitlines()
    i = 0
    while i < len(raw):
        start = i + 1
        buf = raw[i]
        while buf.rstrip().endswith("\\") and i + 1 < len(raw):
            buf = buf.rstrip()[:-1] + " " + raw[i + 1].strip()
            i += 1
        yield start, buf
        i += 1


def in_exemption_scope(rel: str) -> bool:
    """True when *rel* is a file this lint reads (every run reads them all):
    an entry anywhere else can never excuse a finding
    (``check_lint_exemptions.py`` refuses it)."""
    root = _repo_root()
    return rel in {p.relative_to(root).as_posix() for p in _target_files(root)}


def scan_file(path: Path, root: Path,
              exemptions: Optional[LintExemptions] = None) -> List[Finding]:
    """Findings in *path*. A finding an entry of *exemptions* covers (same
    file, ``match`` on its logical line) is dropped, and the entry recorded
    as used."""
    rel = path.relative_to(root).as_posix()
    go_only = _go_only(rel)
    findings: List[Finding] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    for lineno, logical in _logical_lines(text):
        found: List[Finding] = []
        stripped = logical.strip()
        # Whole-line comment — incl. Makefile recipe comments that carry the
        # `@` silence prefix (`@# ...`), whose body is documentation only.
        comment_body = stripped[1:].lstrip() if stripped.startswith("@") else stripped
        if comment_body.startswith("#"):
            continue
        # Scan EACH `&&`/`;`/`|`-separated command, so a chained second
        # `pip install bar` can't hide behind a pinned first one.
        for seg in _SEGMENT_SPLIT.split(logical):
            m = None if go_only else _PIP_RE.search(seg)
            if m:
                bad = _pip_unpinned(m.group("rest"))
                if bad:
                    found.append(Finding(rel, lineno, "pip",
                                         f"unpinned package(s): {', '.join(bad)}", stripped))
            gm = _GO_RE.search(seg)
            if gm:
                found.append(Finding(rel, lineno, "go",
                                     f"`go {gm.group('verb')} {gm.group('mod')}@{gm.group('ver')}`", stripped))
            nm = None if go_only else _NPM_RE.search(seg)
            if nm:
                bad = _npm_unpinned(nm.group("rest"))
                if bad:
                    found.append(Finding(rel, lineno, "npm",
                                         f"unpinned package(s): {', '.join(bad)}", stripped))
        for f in found:
            if exemptions is None or exemptions.exempt(rel, logical) is None:
                findings.append(f)
    return findings


def scan_repo(root: Path,
              exemptions: Optional[LintExemptions] = None) -> List[Finding]:
    findings: List[Finding] = []
    for path in _target_files(root):
        findings.extend(scan_file(path, root, exemptions))
    return findings


def main() -> int:
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Block unpinned pip/go/npm dependency installs in "
        "CI/build files (#1158). Pin via requirements/ci-constraints.txt "
        "(pip -c) or an explicit @version (go install).")
    parser.add_argument("--root", default=str(_repo_root()),
                        help="Repo root to scan.")
    parser.add_argument("--ci", action="store_true", help="Exit 1 on any finding.")
    args = parser.parse_args()

    root = Path(args.root)
    if not (root / ".github").is_dir() and not (root / "Makefile").is_file():
        print(f"ERROR: does not look like the repo root: {root}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        exemptions = LintExemptions("unpinned-deps", scope="full", root=root)
    except ExemptionFileError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        targets = _target_files(root)
    except _lib_makefile.MakefileReadError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    findings = scan_repo(root, exemptions)
    stale = exemptions.unmatched(p.relative_to(root).as_posix() for p in targets)
    for ex in exemptions.used:
        print(f"  EXEMPT {ex.describe()} — {ex.reason}")
    if findings:
        print("❌ unpinned dependency install(s) found "
              "(pin via requirements/ci-constraints.txt or an explicit @version; "
              "an accepted one is an entry in lint-exemptions.toml):")
        for f in findings:
            print(f"  - {f.file}:{f.lineno} [{f.kind}] {f.detail}")
            print(f"      {f.line}")
    if stale:
        print(stale_message(stale))
    if not findings and not stale:
        print("✅ no unpinned pip/go/npm installs in CI/build files.")

    if (findings or stale) and args.ci:
        return EXIT_VIOLATION
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
