#!/usr/bin/env python3
"""check_orphan_lint.py — orphan / dead-lint detector (#717; supersedes #456 residue).

Why this exists
---------------
``scripts/tools/dx/generate_tool_map.py`` globs ``scripts/tools/lint/check_*.py``,
so a newly-added lint is guaranteed to be *recorded* into ``tool-map.{md,en.md}``
(the ``tool-map-check`` hard gate). But being documented is not being *run*: if a
new ``check_*.py`` is wired into no runner, it is a **dead lint** — it exists, it is
documented, and it never executes. #141 Track A had to *revive a dead exporter check
by hand*; dead-lint is a real, human-caught failure mode. This gate makes the
detection mechanical.

``check_structure.py`` already enforces script *placement* (ops/dx/lint buckets); it
does NOT check *registration*. This lint closes that residual gap.

What counts as "live"
---------------------
A ``check_*.py`` is **live** when its filename appears as an invocation in ANY
repo-internal runner (the "被任一 runner 引用" reference graph from #717's scope):

  - ``.pre-commit-config.yaml``        — an ``entry:`` hook
  - ``scripts/tools/validate_all.py``  — the ``TOOLS`` registry, **but only
    the rows some automatic caller actually selects** (see below)
  - ``Makefile``                       — a recipe target
  - ``.github/workflows/*.{yml,yaml}`` — a ``run:`` step
  - any sibling script under ``scripts/`` *outside* ``scripts/tools/lint/``
    (e.g. ``dx/pr_preflight.py`` runs ``check_pr_scope_drift``)

Design note — broader than the two runners the #717 body names
--------------------------------------------------------------
The issue body names only pre-commit + ``validate_all`` as runners, but its Scope
section says "只查『可執行 lint 是否被任一 runner 引用』的 repo-internal 引用圖".
Honouring the literal two-runner list would false-flag checks that legitimately
run via Makefile / CI / a sibling script, forcing a static allowlist of entries
that are not actually orphans — a fail-open design (if such a check were later
*removed* from CI, the allowlist would keep hiding it). The reference-graph model is
self-maintaining instead: a check is live iff some runner still invokes it, and a
later removal re-surfaces it. So this gate scans the full runner graph and the
allowlist stays reserved for *genuinely* runner-less checks.

Registry membership is not execution (#1492)
-------------------------------------------
``validate_all.py``'s ``TOOLS`` registry used to count as a runner by itself.
It is not one: every automatic caller of ``validate_all.py`` (``make
lint-docs``, ``docs-ci.yaml``) passes ``--only <list>`` and runs only those
rows. Measured on #1492: 33 registry rows, two ``--only`` lists, and ONE row
(``frontmatter_versions``) that no caller selected and no other runner
invoked — yet this gate said "all wired", and #1480 was misled by that green.
So the registry is now read for REACHABILITY: a row counts as wired iff some
automatic caller selects its key with ``--only`` or runs ``validate_all.py``
with flags but no ``--only`` (``--skip`` subtracted in both shapes; a call
with no flags at all reaches nothing; only executable text is read — see
``registry_reachable``). ``validate_all.py`` itself is no longer in the corpus —
its row strings would otherwise rescue every registered lint by name.

Why ``scripts/tools/lint/`` is excluded from the referencer set
---------------------------------------------------------------
Lint files routinely mention *other* checks' filenames in their docstrings
(cross-references, design notes). Counting those prose mentions as "references"
would mask a dead lint behind a comment. Most cross-script invokers live in
``scripts/tools/dx/`` / ``ops/``. The one exception is a lint SHELL script that
runs a check as a step (``mkdocs_strict_check.sh`` runs
``check_docs_site_loads.py`` on the site it just built, #4918): its calls are
read too, but only what would execute (``lint_shell_calls`` — comment lines
dropped), so a prose mention in a lint still rescues nothing.

Every executable under ``scripts/`` (#5021)
------------------------------------------
The same question, asked of every script, not only ``check_*.py``: a file under
``scripts/`` that is meant to be RUN (git mode 100755, or a ``.sh`` / ``.py`` /
``.bash`` starting with a shebang) must have a runner — ``Makefile``,
``.pre-commit-config.yaml``, ``.github/`` (workflows and actions), GitLab CI,
``.claude/settings.json`` hooks and the scripts under ``.claude/hooks/`` they
run (``session-start.sh`` installs ``scripts/hooks/commit-msg``),
``.devcontainer/``, a component's code or image (the da-tools entrypoint
dispatches ``scripts/tools/**``), another file under ``scripts/``, or a test
under ``tests/``. A test counts by design: a script with a unit test that
imports or runs it is kept alive by that test. The cost is that any ``.py`` /
``.sh`` under ``tests/`` that merely names the path counts too; this lint's own
test is the one excluded (``_NOT_RUNNERS``), because its fixtures name real
scripts. Its
basename, its repo path, or (for Python) an ``import`` of its module counts,
but only in the text that would execute: comment lines and trailing comments
are dropped, and a Python file's docstrings and ``#`` comments are blanked
(``executable_reference_text``), so a usage line in the script's own
docstring, or a comment elsewhere, rescues nothing. The file's own text never
counts for itself. Docs are not runners: a script only a page tells a human to
run is manual-only and says so in the exemption file (below).

Exemptions
----------
A script that is intentionally standalone (manual-only, run by a human on
demand, wired to no runner) is excused by a whole-file entry in the repo-root
``lint-exemptions.toml`` — ``lint = "orphan-lint"``, the script's path, no
``match``, and a ``reason`` (lint-policy.md §5). An entry for a script that is
no longer orphaned covers nothing and is reported stale (rc 1 with ``--ci``),
so it cannot outlive the reason it was written for. Prefer wiring a script into
a runner, or deleting it, over exempting it. Helper modules are
``_``-prefixed (``_lib*.py`` / ``_lint_helpers.py``) and never match the
``check_*.py`` glob; without a shebang or the exec bit they are not
"executables" either.

Known limitation (accepted, like check_lint_toolchain_fit.py): detection is a
word-boundary filename match against the runner corpus (see ``_is_referenced`` —
not a bare substring, so ``disable_check_foo.py`` / a ``.pyc`` path no longer masks
``check_foo.py``). It is still a tripwire, not an airtight proof: a runner that
builds the script name dynamically from pieces would slip through, and ANY mention
of the *exact* filename inside a *runner* file (not a lint file, which we already
exclude) still reads as live — a comment, a docstring, or a usage hint printed by a
sibling script under ``scripts/``. That second shape is not hypothetical: this
docstring once cited two sibling scripts as invokers when each only named the check
in a comment (#1984).

Scope discipline (#717)
-----------------------
Repo-internal reference-graph only. This does NOT reimplement #456's staged-diff
heuristic (high false-positive; the wiring-triple body is already covered by
``tool-map-check`` / ``build-completeness-check`` / ``cli-coverage-check`` /
``doc-datools-cmds`` / ``check_changelog_no_tbd``). We also trust that the runners
themselves are live — a lint wired only into a runner that is itself never invoked
("second-order orphan") is out of scope; in practice every runner here (pre-commit,
the validate_all Drift-Detection CI job, Makefile targets, workflows) is reachable.

Usage:
    python3 scripts/tools/lint/check_orphan_lint.py        # report mode
    python3 scripts/tools/lint/check_orphan_lint.py --ci   # exit 1 on orphans

Exit codes (see scripts/tools/_lib_exitcodes.py):
    0 = no orphan lints or scripts
    1 = orphan / dead lint(s) or script(s), or a stale exemption (--ci mode)
    2 = caller/environment error (lint dir missing, lint-exemptions.toml
        unreadable or invalid, git ls-files failed)
"""
from __future__ import annotations

import ast
import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)                     # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
import _lib_makefile  # noqa: E402  (#5021: the Makefile and the files it includes)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lint_exemptions import (  # noqa: E402  (#5021)
    ExemptionFileError, LintExemptions, stale_message)

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

# ── Config ──────────────────────────────────────────────────────────

# Directories to never descend into when scanning scripts/ for sibling-script
# referencers. Tree-walking under scripts/ must skip local virtualenvs and vendored
# trees: a dev's scripts/.venv/ holds thousands of third-party .py files that would
# explode the corpus (slow / OOM) and could even false-rescue a dead lint by an
# incidental filename collision in dependency source.
_SKIP_DIRS = frozenset({
    "__pycache__", ".venv", "venv", ".tox", ".nox",
    "node_modules", ".git", ".mypy_cache", ".pytest_cache",
})

# ── Reference-graph builders ────────────────────────────────────────

def find_check_lints(lint_dir: Path) -> list[str]:
    """Return sorted basenames of executable lints (check_*.py) in lint_dir."""
    return sorted(p.name for p in lint_dir.glob("check_*.py"))


def gather_referencers(project_root: Path, lint_dir: Path) -> list[Path]:
    """Collect every repo-internal runner file that may invoke a check_*.py.

    Excludes scripts/tools/lint/ itself (lint files cross-reference each other in
    prose; those mentions are not invocations — see module docstring).
    """
    referencers: list[Path] = []

    p = project_root / ".pre-commit-config.yaml"
    if p.exists():
        referencers.append(p)
    # The Makefile and every file it includes, as make reads them (#5021).
    referencers.extend(_lib_makefile.sources(project_root, missing_ok=True))

    workflows = project_root / ".github" / "workflows"
    if workflows.is_dir():
        referencers.extend(sorted(workflows.glob("*.yml")))
        referencers.extend(sorted(workflows.glob("*.yaml")))

    # GitLab CI is a first-class runner too (the repo carries GitLab lineage,
    # e.g. .gitlab/ci/config-diff.gitlab-ci.yml). Include it so a lint wired
    # only into GitLab CI is not false-flagged as orphan.
    root_gitlab_ci = project_root / ".gitlab-ci.yml"
    if root_gitlab_ci.exists():
        referencers.append(root_gitlab_ci)
    gitlab_dir = project_root / ".gitlab"
    if gitlab_dir.is_dir():
        referencers.extend(sorted(gitlab_dir.glob("**/*.yml")))
        referencers.extend(sorted(gitlab_dir.glob("**/*.yaml")))

    scripts_dir = project_root / "scripts"
    if scripts_dir.is_dir():
        for pattern in ("**/*.py", "**/*.sh"):
            for p in scripts_dir.glob(pattern):
                # skip venv / vendored trees — matched relative to scripts/,
                # so a checkout under e.g. .../venv/repo/ keeps its runners
                # (#1810)
                if _SKIP_DIRS.intersection(p.relative_to(scripts_dir).parts):
                    continue
                if p.parent == lint_dir:  # lint files are not referencers
                    continue
                if p.name == "validate_all.py":  # the registry is not a runner (#1492)
                    continue
                referencers.append(p)

    return referencers


# An INVOCATION of validate_all.py: a `python`/`python3` (optionally `-X utf8`)
# prefix, or a `scripts/tools/` path — a docstring's usage line, a YAML job
# `name:`, or a comment saying "(validate_all.py," is prose, not a call.
_VALIDATE_ALL_CALL = re.compile(
    r"(?:python3?\s+(?:-X\s+utf8\s+)?(?:\./)?(?:scripts/tools/)?"
    r"|(?:\./)?scripts/tools/)validate_all\.py(?![\w./])"
    # the rest of the line, PLUS following lines that are option
    # continuations (a YAML `>-`/`|` block lists one flag per line)
    # (an option starts `-x`/`--xx`; a YAML `- name:` list item or a
    # make `-@cmd` prefix does not, and gluing those made a zero-flag
    # call look flagged — blind review)
    r"([^\n]*(?:\n[ \t]+-{1,2}[A-Za-z][^\n]*)*)")
_ONLY_ARG = re.compile(r"--only[\s=]+[\"']?([\w,-]+)")
_SKIP_ARG = re.compile(r"--skip[\s=]+[\"']?([\w,-]+)")


def _executable_text(text: str, suffix: str = "") -> str:
    """Runner text reduced to what would EXECUTE.

    ``#`` comment lines and trailing ``  # …`` comments are dropped, a
    Python file's string literals (docstrings carry usage lines such as
    ``python3 scripts/tools/validate_all.py --ci``) are blanked via AST, and
    backslash line continuations are joined — a Makefile recipe spreads
    ``--only`` over two lines, and a comment or usage line that mentions
    ``validate_all.py`` is not a call (blind review found both shapes
    flipping the gate fail-open).
    """
    if suffix == ".py":
        try:
            tree = ast.parse(text)
            lines = text.splitlines(keepends=True)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    for i in range(node.lineno - 1, node.end_lineno):
                        lines[i] = "\n"
            text = "".join(lines)
        except SyntaxError:
            pass
    kept = []
    for ln in text.splitlines():
        if ln.lstrip().startswith("#"):
            continue
        kept.append(re.sub(r"\s+#.*$", "", ln))
    return re.sub(r"\\\n\s*", " ", "\n".join(kept))


def registry_entries(project_root: Path) -> dict[str, str]:
    """``validate_all.TOOLS`` as {key: check basename}, read via AST so a
    registry that does not import (or is absent) yields {} instead of a crash."""
    va = project_root / "scripts" / "tools" / "validate_all.py"
    if not va.is_file():
        return {}
    try:
        tree = ast.parse(va.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        return {}
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "TOOLS" for t in node.targets)
                and isinstance(node.value, (ast.List, ast.Tuple))):
            continue
        for elt in node.value.elts:
            if isinstance(elt, ast.Tuple) and len(elt.elts) >= 2:
                try:
                    key, rel = ast.literal_eval(elt.elts[0]), ast.literal_eval(elt.elts[1])
                except ValueError:
                    continue
                if isinstance(key, str) and isinstance(rel, str):
                    out[key] = Path(rel).name
    return out


def registry_reachable(project_root: Path, referencers: list[Path]) -> set[str]:
    """Basenames of registry rows some automatic caller really runs.

    A caller is any referencer line invoking ``validate_all.py``: with
    ``--only k1,k2`` it reaches exactly those keys; with flags but no
    ``--only`` (and not ``--list`` / ``--help``) it reaches every row; in
    both shapes ``--skip`` is subtracted, as the runner does
    (``validate_all.py``: ``n in chosen and n not in skip_set``). A call with
    no flags at all is not a known caller shape and reaches nothing (fail
    closed). Membership alone reaches nothing — that is the #1492 defect.

    Only what would EXECUTE is read (``_executable_text``): comment lines,
    a Python sibling's string literals (so an argv list such as
    ``["python3", "scripts/tools/validate_all.py", "--only", "a"]`` is
    invisible — fail closed; a ``.sh`` sibling's ``echo`` of a usage line is
    NOT blanked), with backslash continuations joined and a YAML block's
    one-option-per-line continuations glued to the call.
    """
    entries = registry_entries(project_root)
    if not entries:
        return set()
    selected: set[str] = set()
    bare_minus: list[set[str]] = []   # one entry per bare caller: its --skip set
    for f in referencers:
        try:
            text = _executable_text(f.read_text(encoding="utf-8", errors="ignore"),
                                    f.suffix)
        except OSError:
            continue
        for m in _VALIDATE_ALL_CALL.finditer(text):
            args = " ".join(m.group(1).split())
            only = _ONLY_ARG.search(args)
            skip = _SKIP_ARG.search(args)
            skipped = set(skip.group(1).split(",")) if skip else set()
            if only:
                selected.update(k for k in only.group(1).split(",")
                                if k and k not in skipped)
            elif "--only" in args or "--list" in args or "--help" in args:
                continue          # unparsable/quoted --only, or not a run: reaches nothing
            elif not args.strip():
                continue          # no flags at all is not a known caller shape: fail closed
            else:
                bare_minus.append(skipped)
    keys = selected & set(entries)
    for skipped in bare_minus:
        keys |= set(entries) - skipped
    return {entries[k] for k in keys}


def lint_shell_calls(lint_dir: Path) -> str:
    """Executable text of the lint dir's own ``*.sh`` scripts.

    A lint shell script can run a check as one of its steps; that is a real
    invocation. Comments are dropped (``_executable_text``), so a ``.sh`` that
    only NAMES a check in a comment does not wire it.
    """
    chunks: list[str] = []
    for f in sorted(lint_dir.glob("*.sh")):
        try:
            chunks.append(_executable_text(
                f.read_text(encoding="utf-8", errors="ignore"), f.suffix))
        except OSError:
            continue
    return "\n".join(chunks)


def read_corpus(referencers: list[Path]) -> str:
    """Concatenate the text of every referencer file (errors ignored)."""
    chunks: list[str] = []
    for f in referencers:
        try:
            chunks.append(f.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
    return "\n".join(chunks)


def _is_referenced(name: str, corpus: str) -> bool:
    """True iff `name` appears as a standalone filename token in `corpus`.

    Word-boundary match, NOT a bare substring: the char before the name must not
    be a filename char and the char after `.py` must not be alphanumeric. This
    stops a longer filename from masking a shorter one —  e.g. a runner invoking
    `disable_check_foo.py` / `old_check_foo.py` must NOT count as referencing the
    distinct `check_foo.py`, and a `.pyc` bytecode path must not count either.
    (It does NOT defang a literal prose mention of the *exact* filename inside a
    runner file; `lint/` — the usual cross-reference source — is already excluded,
    and commented-out invocations in Makefile/CI are rare.)
    """
    pattern = rf"(?<![A-Za-z0-9_-]){re.escape(name)}(?![A-Za-z0-9_])"
    return re.search(pattern, corpus) is not None


def find_orphans(
    check_lints: list[str],
    corpus: str,
    allowlist: dict[str, str] | None = None,
    reachable: set[str] | frozenset[str] = frozenset(),
) -> list[str]:
    """Return check_*.py basenames neither referenced in the runner corpus nor
    reachable through a selected ``validate_all`` registry row (#1492).

    Allowlisted basenames are never reported.
    """
    allow = set(allowlist or {})
    orphans = []
    for name in check_lints:
        if name in allow:
            continue
        if name in reachable:
            continue
        if not _is_referenced(name, corpus):
            orphans.append(name)
    return orphans


# ── Every executable under scripts/ (#5021) ─────────────────────────

SCRIPTS_DIR = "scripts"
_SHEBANG_SUFFIXES = (".sh", ".py", ".bash")
# Runner files outside scripts/: these exact paths, plus every file under the
# prefixes below whose suffix (or name) says it holds code or CI config.
_RUNNER_FILES = frozenset({
    "Makefile", ".pre-commit-config.yaml", ".claude/settings.json", ".gitlab-ci.yml",
})
_RUNNER_PREFIXES = (".github/", ".gitlab/", ".devcontainer/", "make/", "components/",
                    "scripts/", "tests/", ".claude/hooks/")
# Files under a runner prefix that are not runners: this lint's own test names
# real script paths in its fixtures, which would keep those scripts "alive".
_NOT_RUNNERS = frozenset({"tests/lint/test_check_orphan_lint.py"})
_RUNNER_SUFFIXES = (".py", ".sh", ".bash", ".bat", ".ps1", ".yml", ".yaml", ".json",
                    ".mk", ".go", ".toml")
# tests/ runs a script from test code, not from fixtures or ledgers that only
# NAME it (tests/ops/datools_deadcode_allowlist.txt lists paths).
_TEST_RUNNER_SUFFIXES = (".py", ".sh")
# A `#` comment: one that opens the line, or one after whitespace.
_HASH_COMMENT = re.compile(r"(?m)(?:^|(?<=\s))#.*$")
_TRIPLE_QUOTED = re.compile(r"(\"\"\"|\'\'\')(?s:.*?)\1")
_WORD_RUN = re.compile(r"[\w./-]+")
_RUN_SUFFIXES = (".py", ".sh", ".bash", ".bat", ".ps1")
_IMPORT_TOKEN = re.compile(
    r"^\s*(?:from\s+([\w.]+)\s+import\b|import\s+([\w.]+(?:\s+as\s+\w+)?"
    r"(?:\s*,\s*[\w.]+(?:\s+as\s+\w+)?)*))", re.M)


def in_exemption_scope(rel: str) -> bool:
    """A lint-exemptions.toml path this lint can report: a file under scripts/
    (a check_*.py lint is one too). Whether it is EXECUTABLE needs its mode
    and first bytes, which the exemption checker does not have; an entry for a
    non-executable never matches a finding and is reported stale."""
    return rel.startswith(SCRIPTS_DIR + "/") and not _SKIP_DIRS.intersection(
        rel.split("/"))


def is_runner_file(rel: str) -> bool:
    """True for a tracked file whose text can run a script (see module docstring)."""
    if rel in _RUNNER_FILES:
        return True
    if rel in _NOT_RUNNERS:
        return False
    if not rel.startswith(_RUNNER_PREFIXES) or _SKIP_DIRS.intersection(rel.split("/")):
        return False
    name = rel.rsplit("/", 1)[-1]
    if rel.startswith("tests/"):
        return name.endswith(_TEST_RUNNER_SUFFIXES)
    return name.endswith(_RUNNER_SUFFIXES) or name.startswith("Dockerfile")


def executable_scripts(entries: list[tuple[str, str]], root: Path) -> list[str]:
    """Repo paths under scripts/ meant to be run: mode 100755, or a shebang
    ``.sh`` / ``.py`` / ``.bash``. ``entries`` is ``git ls-files -s``'s
    (mode, path) pairs."""
    out = []
    for mode, rel in entries:
        if not in_exemption_scope(rel):
            continue
        if mode == "100755":
            out.append(rel)
            continue
        if rel.endswith(_SHEBANG_SUFFIXES):
            try:
                with open(root / rel, "rb") as fh:
                    if fh.read(2) == b"#!":
                        out.append(rel)
            except OSError:
                continue
    return sorted(out)


def _blank_python_noise(text: str) -> str:
    """Python source with triple-quoted strings and ``#`` comments blanked.

    Docstrings (a usage line naming the script) are triple-quoted; so are
    embedded fixture files, which are not executions either. An ordinary
    string literal stays: an argv list is a call. Done by pattern, not by
    ``ast`` / ``tokenize`` (seconds over tests/): a ``\"\"\"`` inside a
    one-quoted string, or a string holding " #", can only blank MORE text,
    which can add an orphan finding but never hide one."""
    return _HASH_COMMENT.sub("", _TRIPLE_QUOTED.sub("", text))


def executable_reference_text(rel: str, text: str) -> str:
    """A runner file's text reduced to what would execute (comments dropped)."""
    if rel.endswith(".py"):
        return _blank_python_noise(text)
    if rel.endswith(".json"):
        return text
    if rel.endswith(".bat"):
        return "\n".join(ln for ln in text.splitlines()
                         if not re.match(r"\s*(?:@?rem\b|::)", ln, re.I))
    if rel.endswith(".go"):
        return "\n".join(re.sub(r"(^|\s)//.*$", "", ln) for ln in text.splitlines())
    return _HASH_COMMENT.sub("", text)


def _raw_tokens(rel: str, code: str) -> set[str]:
    """``scripts/…`` paths and bare basenames named in ``code`` (each maximal
    run of path characters is one token: ``disable_check_foo.py`` and
    ``check_foo.pyc`` do not name ``check_foo.py``), plus ``py:<module>``
    imports for a Python file. A run holding a ``scripts/…`` path yields that
    path alone, not its basename too."""
    tokens: set[str] = set()
    for run in set(_WORD_RUN.findall(code)):
        if "." not in run and "/" not in run:
            continue
        run = run.rstrip(".")
        at = run.find(SCRIPTS_DIR + "/")
        if at == 0 or (at > 0 and run[at - 1] == "/"):
            # A repo path credits that path only: `scripts/a/x.sh` must not
            # keep a different `scripts/b/x.sh` alive through the basename.
            tokens.add(run[at:].rstrip("/"))
            continue
        base = run.rsplit("/", 1)[-1]
        if base.endswith(_RUN_SUFFIXES):
            tokens.add(base)
    if rel.endswith(".py"):
        for frm, imp in _IMPORT_TOKEN.findall(code):
            names = [frm] if frm else [n.split()[0] for n in imp.split(",")]
            tokens.update("py:" + n.strip().rsplit(".", 1)[-1] for n in names if n.strip())
    return tokens


def reference_tokens(rel: str, text: str) -> set[str]:
    """What one runner file names: basenames (``x.py``), repo paths
    (``scripts/…``) and, from a Python file, imported module names
    (``py:<module>``, last dotted component) — in the text that executes."""
    return _raw_tokens(rel, executable_reference_text(rel, text))


def script_keys(rel: str) -> list[str]:
    """The tokens that name script ``rel``: its path, basename, module."""
    name = rel.rsplit("/", 1)[-1]
    keys = [rel]
    if "." in name:
        keys.append(name)
    if name.endswith(".py"):
        keys.append("py:" + name[:-3])
    return keys


def build_reference_index(root: Path, tracked: list[str],
                          wanted: set[str] | None = None) -> dict[str, set[str]]:
    """token -> the runner files that name it.

    With ``wanted`` (the scripts' keys), a file whose raw text names none of
    them is skipped before the costly comment/docstring reduction — reducing
    can only remove tokens, never add one."""
    index: dict[str, set[str]] = {}
    for rel in tracked:
        if not is_runner_file(rel):
            continue
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if wanted is not None and not (_raw_tokens(rel, text) & wanted):
            continue
        for tok in reference_tokens(rel, text):
            index.setdefault(tok, set()).add(rel)
    return index


def find_orphan_scripts(scripts: list[str], index: dict[str, set[str]]) -> list[str]:
    """Executables no runner file OTHER THAN ITSELF names."""
    orphans = []
    for rel in scripts:
        keys = script_keys(rel)
        if not any(index.get(k, set()) - {rel} for k in keys):
            orphans.append(rel)
    return orphans


def git_index(root: Path) -> list[tuple[str, str]]:
    """(mode, path) of every tracked file. Raises OSError when git fails."""
    import subprocess  # noqa: PLC0415
    out = subprocess.run(["git", "ls-files", "-s", "-z"], cwd=root, capture_output=True,
                         check=False, timeout=60)
    if out.returncode != 0:
        raise OSError(out.stderr.decode("utf-8", "replace").strip() or "git ls-files failed")
    entries = []
    for rec in out.stdout.decode("utf-8", "surrogateescape").split("\0"):
        if not rec:
            continue
        meta, _, path = rec.partition("\t")
        entries.append((meta.split()[0], path))
    return entries


# ── Main ────────────────────────────────────────────────────────────

def main() -> int:
    """CLI entry point: orphan / dead-lint detector."""
    parser = ToolArgumentParser(
        description="Detect lint scripts wired into no runner (dead lints).",
    )
    parser.add_argument(
        "--ci", action="store_true",
        help="Exit with code 1 on orphans (for CI/pre-commit)",
    )
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parents[3]
    lint_dir = project_root / "scripts" / "tools" / "lint"
    if not lint_dir.is_dir():
        print(f"✗ lint dir not found: {lint_dir}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    try:
        exemptions = LintExemptions("orphan-lint", scope="full", whole_file=True,
                                    root=project_root)
        entries = git_index(project_root)
    except (ExemptionFileError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    check_lints = find_check_lints(lint_dir)
    try:
        referencers = gather_referencers(project_root, lint_dir)
    except (_lib_makefile.MakefileReadError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    corpus = read_corpus(referencers) + "\n" + lint_shell_calls(lint_dir)
    reachable = registry_reachable(project_root, referencers)
    registry = registry_entries(project_root)
    lint_rel = lint_dir.relative_to(project_root).as_posix()
    orphans = [n for n in find_orphans(check_lints, corpus, reachable=reachable)
               if exemptions.exempt(f"{lint_rel}/{n}") is None]

    scripts = executable_scripts(entries, project_root)
    wanted = {k for rel in scripts for k in script_keys(rel)}
    index = build_reference_index(project_root, [p for _, p in entries], wanted)
    orphan_scripts = [r for r in find_orphan_scripts(scripts, index)
                      if exemptions.exempt(r) is None]
    # Every in-scope tracked file, not only today's executables: an exempted
    # script that lost its shebang or exec bit is no finding, so its entry is
    # stale and must say so.
    stale = exemptions.unmatched([p for _, p in entries if in_exemption_scope(p)]
                                 + [f"{lint_rel}/{n}" for n in check_lints])

    if not orphans and not orphan_scripts and not stale:
        used = len(exemptions.used)
        note = f" ({used} manual-only, in lint-exemptions.toml)" if used else ""
        print(f"✓ All {len(check_lints)} executable lints and {len(scripts)} "
              f"executable scripts are wired to a runner{note}.")
        return EXIT_OK

    if orphans:
        print("✗ Orphan / dead lint(s) — wired into no runner:")
        registered = {v: k for k, v in registry.items()}
        for name in orphans:
            if name in registered:
                print(f"  DEAD  scripts/tools/lint/{name}  (in validate_all TOOLS as "
                      f"'{registered[name]}', but no automatic caller selects it "
                      f"with --only — registry membership is not execution, #1492)")
            else:
                print(f"  DEAD  scripts/tools/lint/{name}")
        print()
        print("Fix: wire each into a runner — a .pre-commit-config.yaml entry:, "
              "a validate_all.py TOOLS row that an automatic --only list SELECTS, "
              "a Makefile recipe, a CI workflow run: step, or invoke it from a "
              "dx/ops sibling script.")
        print()
    if orphan_scripts:
        print("✗ Executable script(s) under scripts/ that nothing runs:")
        for rel in orphan_scripts:
            print(f"  NO-RUNNER  {rel}")
        print()
        print("Fix: delete it if it is dead; else run it from the Makefile, "
              "pre-commit, a workflow, .claude/settings.json, another script or a "
              "test.")
        print()
    if orphans or orphan_scripts:
        print("If it is genuinely manual-only, add a whole-file entry to "
              "lint-exemptions.toml: lint = \"orphan-lint\", its path, and a "
              "reason (docs/internal/lint-policy.md §5).")
    if stale:
        print(stale_message(stale))

    return EXIT_VIOLATION if args.ci else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
