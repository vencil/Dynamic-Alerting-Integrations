"""Cross-platform compatibility helpers for Dynamic Alerting CLI tools.

Stdlib-only by design: this module is imported by tools that otherwise have
zero third-party dependencies (e.g. state_reconcile, rule_pack_diff), so we
must NOT pull in yaml / requests / etc. transitively. If a helper would
need a third-party dep, it belongs in _lib_io / _lib_validation / etc.,
not here.

Module history:
  - Introduced 2026-05-12 alongside #432 to consolidate the
    `_try_utf8_stdout()` helper that had been duplicated across four tools
    (state_reconcile, rule_pack_diff, silencer_drift_check,
    analyze_bench_history) after each was found to crash on legacy Windows
    console codecs (cp950 / cp936 / cp1252) when rendering Unicode
    characters (✓ ⚠️ ➕ ≤ → etc.) to stdout. PR comment trail on #422
    (round-2 self-review) → #424 (round-2) → #431 (round-2) → #67 hands-on
    discovered the bug class one-at-a-time; once #67 surfaced the 4th
    instance the duplication-cost crossed into refactor territory.
"""
from __future__ import annotations

import sys


def try_utf8_stdout() -> None:
    """Best-effort: reconfigure stdout to UTF-8 with replacement errors.

    Why this exists:
        CLI tools in this repo emit Unicode characters (emoji ✓ ⚠️ ➕,
        math symbols ≤, arrows →) in their stdout. Modern terminals
        (UTF-8 Linux, macOS, Windows Terminal, Docker Alpine bundle)
        handle these natively; legacy Windows consoles default to
        cp950 (zh-TW) / cp936 (zh-CN) / cp1252 (Western) which CAN'T
        encode most emoji — Python raises UnicodeEncodeError mid-print,
        killing the tool.

    What this does:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        - encoding="utf-8": stdout bytes are now valid UTF-8 regardless
          of terminal locale
        - errors="replace": any character the codec still can't represent
          gets substituted with "?" rather than crashing
        Legacy terminal then interprets UTF-8 bytes as its local codec,
        producing garbled-but-non-fatal output. Modern terminal renders
        emoji correctly. Output piped to a file is clean UTF-8 either way.

    Why best-effort (the try/except):
        - Python <3.7 lacks sys.stdout.reconfigure (AttributeError)
        - pytest's capsys / custom stdout wrappers don't support reconfigure
          (AttributeError or OSError depending on wrapper)
        - In all those cases, fall through silently — output may degrade
          but the tool keeps running. The original encoding crash is the
          worst possible UX; anything else is an improvement.

    Why stdout only (not stderr):
        Python's default stderr already uses errors="backslashreplace" so
        stderr writes never crash — they just show "\\u2713" instead of "✓".
        That's cosmetic, not fatal, so we don't reconfigure it.

    Call site:
        Add `try_utf8_stdout()` as the first line of `main()`. Idempotent —
        safe to call multiple times.

    Scope note (post-PR #432 audit):
        Currently called from four tools (state_reconcile, rule_pack_diff,
        silencer_drift_check, analyze_bench_history) that ship in v2.8.0.
        A grep for `print.*[✓⚠➕→]` reveals 20+ additional ops/ and dx/
        tools that ALSO emit emoji to stdout and would crash on the same
        legacy Windows codecs. They were NOT migrated in PR #432 because
        the existing user base hasn't filed bug reports — those tools are
        most often invoked inside the Docker image (Alpine UTF-8) or
        modern Windows Terminal (UTF-8), where the crash doesn't trigger.
        Apply this helper proactively when next touching one of those
        tools; don't sweep all 20+ in a single PR (high diff cost,
        low immediate user impact).

    sys.path side-effect note:
        Tools importing this helper use the standard sys.path insert
        pattern (see lint_custom_rules.py et al.). This pollutes the
        importer's sys.path globally and is technically a side-effect
        at module import time. Verified via the 137-test suite (state-
        reconcile + rule-pack-diff + silencer-drift-check) that this
        doesn't break pytest, since conftest.py manages test sys.path
        independently. Live with it; cleaner alternatives (e.g.
        package-relative imports) would require restructuring scripts/
        tools/ into proper Python packages — out of scope.
    """
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        # Older Python, non-stream stdout, or pytest capture wrapper.
        # Output may degrade but won't crash. Defensive fallthrough.
        pass


def harden_stdout_errors() -> None:
    """Best-effort: make stdout degrade (not crash) on unencodable chars.

    Why this exists (Wave 7, da-tools ROI round 4):
        `try_utf8_stdout()` above is called as the first line of `main()`,
        but argparse's `--help` prints (and exits) inside
        `parser.parse_args()` — i.e. BEFORE any main()-body call runs.
        On a zh-TW Windows console (cp950) a help text containing e.g.
        '≥' (U+2265) therefore crashed with UnicodeEncodeError and a
        non-zero exit, breaking the "--help always exits 0" contract on
        the exact consoles our customer base uses. The only spot that
        is guaranteed to run before parse_args() is module import — so
        this helper is invoked at import time of the shared root libs
        (_lib_compat itself, plus _lib_exitcodes / _lib_python /
        _lib_godispatch chain-import it). Every ops tool imports at
        least one of those four at module level (gate:
        tests/shared/test_console_encoding_resilience.py).

    What this does (and deliberately does NOT do):
        sys.stdout.reconfigure(errors="backslashreplace")
        - errors only, encoding UNTOUCHED: the console's native codec
          (cp950 / cp936 / cp1252 / utf-8) keeps rendering everything it
          CAN encode — Traditional Chinese help stays readable on cp950
          — and only the rare unencodable char degrades to '\\uXXXX'.
          (Contrast try_utf8_stdout(), which forces UTF-8 bytes: right
          for tools that opted in, but as an import-time default it
          would mojibake ALL Chinese text on legacy consoles.)
        - "backslashreplace" over "replace": info-preserving ('\\u2265'
          instead of '?') and matches Python's own stderr default.
          JSON-safety note: for BMP chars U+0100–U+FFFF the artifact is
          '\\uXXXX', which is itself a valid JSON escape — so the common
          case (this repo's status symbols ✓ ⚠ ➕ → ≥ ≤ are all BMP)
          keeps non-ensure_ascii --json output parseable on a legacy
          console. Latin-1 (U+0080–U+00FF → '\\xXX') and astral
          (→ '\\UXXXXXXXX') artifacts are NOT valid JSON; those --json
          outputs would need `| jq` to fail rather than parse a garbled
          char — still a strict improvement over the previous hard crash,
          just not silently-correct. (This window is invisible to the
          #1112 --json gate, which runs under utf-8 where this hook is a
          no-op.)
        - On UTF-8 stdout this is a byte-for-byte no-op (UTF-8 encodes
          everything), so CI / modern terminals / piped-to-file output
          are unchanged.

    Interaction with try_utf8_stdout():
        Independent and compatible. Tools that call try_utf8_stdout()
        in main() still get their historical UTF-8-forced stdout; this
        hook only covers the import→parse_args window and tools that
        never adopted the main() call.

    Why best-effort (the try/except):
        Guards genuinely non-reconfigurable stdout: Python <3.7 (no
        .reconfigure), plain StringIO stand-ins, or detached streams.
        NOTE — modern pytest capture (CaptureIO / fd-capture TextIOWrapper)
        DOES support .reconfigure(); under pytest this call succeeds and
        flips the capture stream's error mode. Verified harmless: capsys is
        function-scoped (no cross-test bleed) and encoding-sensitive tests
        use their own monkeypatched fake streams — the full suite passes
        with this side effect live. Idempotent: _lib_compat's module body
        runs once per process (sys.modules cache) however many carriers
        chain-import it, and reconfigure() is itself idempotent.
    """
    try:
        sys.stdout.reconfigure(errors="backslashreplace")
    except (AttributeError, OSError):
        # Non-reconfigurable stdout (pytest capture, StringIO, old
        # Python). Defensive fallthrough — worst case is the historical
        # behavior, never worse.
        pass


# Import-time side effect (intentional; see harden_stdout_errors docstring):
# hardening must land before argparse.parse_args() can print --help, and
# module import of a shared root lib is the only guaranteed pre-parse hook.
harden_stdout_errors()


# ── GitHub Actions workflow commands (#4626) ──
#
# The one place a tool prints a `::error::`-style line. The runner parses a
# line on stdout AND stderr as a command when, after leading white space, it
# starts with `::`; its message runs to the end of the line, and a property
# ends at `,` or at the `::` before the message. So a message or a property
# value built from data (a file's line, a peer's answer) has to be escaped as
# the runner unescapes it (actions/runner ActionCommand.cs,
# `_escapeDataMappings` / `_escapePropertyMappings`), or a newline in it
# starts a second, forged command. Gate: tests/shared/test_workflow_command.py
# refuses a command literal anywhere else.

#: The commands a tool may send. Deliberately not the runner's whole list:
#: none of the tools sets outputs, env, paths or masks, or stops commands.
WORKFLOW_COMMANDS = frozenset({"error", "warning", "notice"})

_PROPERTY_NAME_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")


def _escape_command_data(value: str) -> str:
    # `%` first, so an escape is not escaped again.
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_command_property(value: str) -> str:
    return _escape_command_data(value).replace(":", "%3A").replace(",", "%2C")


def format_workflow_command(command: str, message: object = "", **properties: object) -> str:
    """One workflow-command line, without its newline: ``::command
    name=value,...::message``, every property value and the message escaped
    as the runner unescapes them. A property given None is left out.
    ValueError on a command outside :data:`WORKFLOW_COMMANDS` or a property
    name that is not letters only (the runner reads a name up to `=`)."""
    if command not in WORKFLOW_COMMANDS:
        raise ValueError(f"not a workflow command a tool may send: {command!r}")
    parts = []
    for name, value in properties.items():
        if not name or not set(name) <= _PROPERTY_NAME_CHARS:
            raise ValueError(f"not a workflow-command property name: {name!r}")
        if value is not None:
            parts.append(f"{name}={_escape_command_property(str(value))}")
    head = f"::{command} {','.join(parts)}" if parts else f"::{command}"
    return f"{head}::{_escape_command_data(str(message))}"


def workflow_command(command: str, message: object = "", *, file=None,
                     **properties: object) -> None:
    """Print :func:`format_workflow_command`'s line to ``file`` (default
    ``sys.stdout``, looked up at call time). It is a command in a GitHub
    Actions log and a plain line anywhere else, as a literal one was."""
    print(format_workflow_command(command, message, **properties),
          file=sys.stdout if file is None else file)


# ── Locating this tree's root from a shipped tool ──
#
# ⛔ Shipped tools must not locate repo content by counting directory levels:
# the image flattens every tool into one directory (`/opt/da-tools/`, three
# ancestors) while a checkout has eight or nine, so a level count is right in
# exactly one of the two layouts (#1494).
#
# ⛔ Nor by "the nearest ancestor holding a project marker" (#2845, after
# #1533 §2). A tree whose own root carries no marker — a vendored or rsync'd
# copy, a `scripts/` dropped into another repo — then took the ENCLOSING
# project's files as its own. Measured: with an outer repo holding a plausible
# but different `tenant-config.schema.json`, `validate-config` and
# `generate-routes --validate` passed an invalid webhook URL with rc 0. The
# root is found by structure instead; see `find_project_root`.
#
# These markers remain only as a test-isolation guard (a staging dir must not
# sit inside any project tree). A dev tool reads its own tree through
# `require_project_root`, or `require_git_project_root` when it also runs git
# there (#2852); taking "the nearest `.git` above me" as the root is held off
# by tests/shared/test_no_nearest_git_root.py.
PROJECT_ROOT_MARKERS = (".git", "Makefile", "pyproject.toml")


def find_project_root(start) -> "Path | None":
    """The root of the tree whose ``scripts/tools/`` contains *start*.

    *start* is a shipped module's directory. Its tree's root is the directory
    holding the ``scripts/tools`` it sits in — the innermost one, so a copy
    nested inside another checkout resolves to the copy. That holds in a
    clone, a git worktree, a ``git archive`` tarball and a vendored copy
    alike, marker or not, and it never reaches an enclosing project.

    Returns None when *start* is not under a ``scripts/tools`` — the da-tools
    image (``/opt/da-tools/``), which carries no repo tree. Callers must treat
    None as "there is no repo here", never as a path to join onto.
    """
    from pathlib import Path

    here = Path(start).resolve()
    for base in (here, *here.parents):
        if base.name == "tools" and base.parent.name == "scripts":
            return base.parent.parent
    return None


# The shape of a release version: `X.Y.Z` with an optional pre-release suffix
# (`2.10.0-rc.1`). ⛔ THE one copy. `bump_docs.py` imports it as `_SEMVER` for
# every rule it rewrites at release, and `read_shipped_da_tools_version` below
# validates VERSION with it, so the version a release writes and the version a
# shipped tool accepts cannot be two different grammars (#2900). It lives here
# rather than in bump_docs because this module ships in the da-tools image and
# bump_docs does not.
SEMVER_PATTERN = r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9._-]+)?"


def read_shipped_da_tools_version(start, problems=None) -> "str | None":
    """The da-tools release the module in *start* ships in, or None.

    *start* is a shipped module's directory. The image's flat layout puts
    ``VERSION`` beside every tool (``/opt/da-tools``); a repo tree keeps it at
    ``components/da-tools/app/VERSION`` under ``find_project_root(start)``.
    Only a value matching ``SEMVER_PATTERN`` counts — the shape `bump_docs.py
    --tools` writes and `release.yaml` holds equal to the ``tools/v*`` tag — so
    a blank, garbled or decoy file reads as None, never as a version.

    *problems*, when a list, receives one ``(path, text)`` per VERSION file
    that EXISTS but does not hold a valid version, so a caller can tell "there
    is no VERSION" from "VERSION says something that is not a version" — two
    different fixes. Callers decide what None means; a generator that writes
    the value into a file must refuse rather than guess (#2900).
    """
    import os
    import re

    cands = [os.path.join(str(start), "VERSION")]
    root = find_project_root(start)  # None inside the image
    if root is not None:
        cands.append(os.path.join(str(root), "components", "da-tools", "app",
                                  "VERSION"))
    for cand in cands:
        try:
            with open(cand, encoding="utf-8") as fh:
                text = fh.read().strip()
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError):
            if problems is not None:
                problems.append((cand, "<unreadable>"))
            continue
        if re.fullmatch(SEMVER_PATTERN, text):
            return text
        if problems is not None:
            problems.append((cand, text))
    return None


def require_project_root(start) -> "Path":
    """``find_project_root`` for a dev tool that only runs from a repo tree.

    Such a tool always sits under ``scripts/tools``, so None means it was
    copied out of any tree: print why and exit 2 (``_lib_exitcodes``'
    EXIT_CALLER_ERROR, as a literal because this module imports no other
    ``_lib_*``) instead of reading an enclosing project's files (#2852).
    """
    root = find_project_root(start)
    if root is None:
        print(f"ERROR: {start} is not inside a scripts/tools tree, so there "
              f"is no repo to read", file=sys.stderr)
        raise SystemExit(2)
    return root


def require_git_project_root(start) -> "Path":
    """``require_project_root`` for a dev tool that also runs git on its tree.

    The structural root (``require_project_root``) says which tree the tool
    sits in; it says nothing about which repository a ``git ls-files`` /
    ``git log`` run there reads. Two things can make git answer for another
    repository, and both are refused here (#2852):

    1. The tree is not the root of a work tree of its own — a copy vendored
       into another repository has no ``.git``, so git walks up and answers
       for the ENCLOSING one. So git is asked where the work tree containing
       the root begins (``rev-parse --show-toplevel``), and that must BE the
       root. git's repo-local environment variables (the names come from
       ``git rev-parse --local-env-vars``, as in ``ops/_gsvc_child.py``) are
       dropped for that question: with ``GIT_DIR`` set, ``--show-toplevel``
       reports the ``-C`` directory itself, whatever it is.
    2. The caller's environment points git elsewhere. The tool's own git
       runs inherit that environment — deliberately: inside this repo's own
       ``git commit -a`` hook, ``GIT_INDEX_FILE`` names ``index.lock``, and
       only it holds what is being committed. So an inherited ``GIT_DIR``
       must be this tree's git dir (``rev-parse --absolute-git-dir``), an
       inherited ``GIT_INDEX_FILE`` must sit in that git dir, and an
       inherited ``GIT_WORK_TREE`` must be the root. A hook of an OUTER
       repository exports its own, and would have every later git read it.

    Kept from the dropped list: the ``GIT_CONFIG*`` carriers (``GIT_CONFIG``,
    ``GIT_CONFIG_PARAMETERS``, ``GIT_CONFIG_COUNT`` / ``_KEY_n`` /
    ``_VALUE_n``). They carry configuration, not where the repository is, and
    they are how ``safe.directory`` reaches git for a clone owned by another
    user; without them that clone is "dubious ownership".

    Paths are compared with ``os.path.samefile`` (the same file on disk), not
    as realpath strings, which differ on case-folding filesystems and 8.3
    names while naming one directory. A relative inherited path is read
    against the root, where the tools' own git resolves it (``-C <root>`` /
    ``cwd=<root>``); a path is never normalized first, so ``..`` after a
    symlink resolves on disk as git opens it; a gitfile ``GIT_DIR`` (a
    linked worktree's ``.git``) is compared by the directory it points at.

    Any refusal — another root, a foreign inherited variable, git missing or
    failing or not listing its variables — prints one line naming the
    structural root and what git or the variable said, and exits 2
    (``_lib_exitcodes``' EXIT_CALLER_ERROR, a literal for the same reason as
    above).
    """
    import os
    import subprocess

    root = require_project_root(start)

    def _refuse(why: str):  # never returns: SystemExit(2)
        print(f"ERROR: {root} cannot be read as a git work tree of its own "
              f"({why}); this tool reads git ls-files / git log and would "
              f"otherwise read another repository (#2852)", file=sys.stderr)
        raise SystemExit(2)

    def _git(*args: str, env=None):
        try:
            return subprocess.run(["git", *args], cwd=str(root), env=env,
                                  capture_output=True, timeout=30)
        except subprocess.TimeoutExpired:
            _refuse(f"`git {' '.join(args)}` timed out")
        except OSError as exc:  # FileNotFoundError: no git; and the rest
            _refuse(f"cannot run git: {exc}")

    def _answer(proc, what: str) -> str:
        if proc.returncode != 0:
            detail = os.fsdecode(proc.stderr).strip().splitlines()
            _refuse(f"`git {what}`: "
                    f"{detail[0] if detail else f'exit {proc.returncode}'}")
        return os.fsdecode(proc.stdout).rstrip("\n")

    def _same(a: str, b, what: str) -> bool:
        try:
            return os.path.samefile(a, b)
        except OSError as exc:
            _refuse(f"{what} {a!r} cannot be compared: {exc}")

    names = _answer(_git("rev-parse", "--local-env-vars"),
                    "rev-parse --local-env-vars").split()
    if "GIT_DIR" not in names:
        # An empty or garbled list would keep every variable it failed to
        # name; fail closed rather than check with GIT_DIR still set.
        _refuse("`git rev-parse --local-env-vars` did not list GIT_DIR")
    env = {k: v for k, v in os.environ.items()
           if k not in names or k.startswith("GIT_CONFIG")}

    top = _answer(_git("-C", str(root), "rev-parse", "--show-toplevel", env=env),
                  "rev-parse --show-toplevel")
    if not _same(top, root, "git's work tree root"):
        _refuse(f"git reports the work tree root {top}")

    git_dir = _answer(_git("-C", str(root), "rev-parse", "--absolute-git-dir",
                           env=env), "rev-parse --absolute-git-dir")
    inherited = (
        ("GIT_DIR", lambda p: p, git_dir, "is not this tree's git dir"),
        ("GIT_INDEX_FILE", os.path.dirname, git_dir,
         "is not inside this tree's git dir"),
        ("GIT_WORK_TREE", lambda p: p, str(root), "is not this tree's root"),
    )
    for var, where, expected, label in inherited:
        value = os.environ.get(var)
        if not value:
            continue
        # A relative value is taken against the root: the tools run their
        # git with `-C <root>` / `cwd=<root>`, where git resolves it. Never
        # normalized: `..` after a symlink must resolve on disk, as git
        # opens it, so samefile sees what git will see.
        path = value if os.path.isabs(value) else os.path.join(str(root), value)
        if var == "GIT_DIR" and os.path.isfile(path):
            # A gitfile (a linked worktree's `.git`) is a GIT_DIR git
            # accepts: compare the directory it points at.
            path = _answer(_git("rev-parse", "--resolve-git-dir", path, env=env),
                           f"rev-parse --resolve-git-dir {path}")
        if not _same(where(path) or ".", expected, f"inherited {var}"):
            _refuse(f"inherited {var}={value} {label} {expected}")
    return root
