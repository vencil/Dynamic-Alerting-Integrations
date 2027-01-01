#!/usr/bin/env python3
"""Changelog fragments (changelog.d/), and the format of commit subjects.

Usage:
    # changelog.d/ fragments (#2102): lint them, or print them assembled
    generate_changelog.py --fragments [PATH ...]
    generate_changelog.py --assemble

    # Every commit subject since the latest tag follows the conventional format
    generate_changelog.py --check [--since REF]

CHANGELOG.md and a release's notes are release_notes.py's.
"""

import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

# Add script dir to path for lib imports
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))

# Pull `try_utf8_stdout` from the shared compat lib at scripts/tools/.
# Migrated in #489 Phase B (was missing encoding setup → would crash on
# legacy Windows cp950/cp936 consoles when printing emoji to stdout).
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))  # Repo tools root
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_io import safe_label  # noqa: E402  (#3276)
from _lib_paths import classify_path  # noqa: E402  (#3276)
# What one entry is, and the cap on its length.
from agent_output_metrics import (  # noqa: E402
    DEFAULT_CAP as ENTRY_CAP,
    iter_entries,
    non_negative_int,
    split_lines,
)

# ── Constants ────────────────────────────────────────────────────────

# Conventional commit regex
COMMIT_RE = re.compile(
    r"^(?P<type>[a-z]+)"
    r"(?:\((?P<scope>[^)]+)\))?"
    r"(?P<breaking>!)?"
    r":\s*(?P<desc>.+)$"
)


# ── Git helpers ──────────────────────────────────────────────────────

def git_cmd(args: List[str]) -> str:
    """Run a git command and return stdout."""
    result = subprocess.run(
        ["git"] + args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    if result.returncode != 0:
        print(f"ERROR: git {' '.join(args)} failed: {result.stderr.strip()}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    return result.stdout.strip()


def get_latest_tag() -> Optional[str]:
    """Get the most recent tag."""
    try:
        result = subprocess.run(
            ["git", "describe", "--tags", "--abbrev=0"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def get_commits_since(since_ref: Optional[str]) -> List[Tuple[str, str]]:
    """Return list of (hash, subject) tuples since a ref."""
    if since_ref:
        log_range = f"{since_ref}..HEAD"
    else:
        log_range = "HEAD"
    raw = git_cmd(["log", log_range, "--pretty=format:%H|%s", "--no-merges"])
    if not raw:
        return []
    commits = []
    for line in raw.split("\n"):
        parts = line.split("|", 1)
        if len(parts) == 2:
            commits.append((parts[0][:12], parts[1]))
    return commits


def load_ignored_commits() -> List[str]:
    """Load the changelog-lint ignore list from .changelog-lint-ignore.

    The file is optional and lives at repo root. Each non-comment,
    non-blank line is a commit SHA prefix (typically 12 chars, matching
    the abbreviated hash produced by get_commits_since()). Lines
    starting with '#' are comments. Trailing whitespace is stripped.

    This exists because GitHub squash-merges can land commits on main
    whose subject doesn't follow conventional commits (e.g. when a PR
    title was never corrected). Rewriting main history is dangerous,
    and the offending commit would otherwise block every subsequent
    `--check` run until a new tag is cut. Listing the SHA here is the
    least-destructive escape hatch.

    An entry only means something while its commit is inside the
    ``<latest tag>..HEAD`` window ``--check`` walks; once a tag is cut past
    it, :func:`stale_ignored_commits` makes ``--check`` fail until the line
    is deleted (#5021).
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        if result.returncode != 0:
            return []
        root = result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return []
    ignore_path = str(Path(root) / ".changelog-lint-ignore")
    if not Path(ignore_path).exists():
        return []
    prefixes: List[str] = []
    try:
        with open(ignore_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                # Allow inline comments after whitespace
                token = line.split()[0]
                if token:
                    prefixes.append(token.lower())
    except OSError:
        return []
    return prefixes


def _git_ok(args: List[str]) -> Optional[subprocess.CompletedProcess]:
    """Run git; None when it could not run at all."""
    try:
        return subprocess.run(["git"] + args, capture_output=True, text=True,
                              encoding="utf-8", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None


def stale_ignored_commits(prefixes: List[str],
                          latest_tag: Optional[str]) -> List[str]:
    """One message per ``.changelog-lint-ignore`` entry that excuses nothing.

    An entry is live only when it names exactly one commit that is reachable
    from HEAD and not from *latest_tag* — the ``<tag>..HEAD`` window
    ``--check`` walks, with the tag from :func:`get_latest_tag` (the same
    ``git describe --tags`` lookup, so every tag line counts). Anything else
    can never skip a commit again: the commit predates the tag, is not on
    this history, or the prefix resolves to nothing / to several commits.
    An unresolvable entry fails rather than passing — "cannot tell" must not
    read as "still needed" (a shallow clone is the usual cause; the message
    says how to deepen it).
    """
    problems: List[str] = []
    for prefix in prefixes:
        r = _git_ok(["rev-parse", "--verify", "--quiet", f"{prefix}^{{commit}}"])
        if r is None or r.returncode != 0 or not r.stdout.strip():
            problems.append(
                f"{prefix}: does not resolve to exactly one commit (unknown, ambiguous, "
                "or missing from a shallow clone: `git fetch --unshallow --tags`)")
            continue
        sha = r.stdout.strip()
        on_head = _git_ok(["merge-base", "--is-ancestor", sha, "HEAD"])
        if on_head is None or on_head.returncode not in (0, 1):
            problems.append(f"{prefix}: cannot tell whether it is reachable from HEAD")
            continue
        if on_head.returncode == 1:
            problems.append(f"{prefix}: not reachable from HEAD, so it skips nothing")
            continue
        if latest_tag:
            before = _git_ok(["merge-base", "--is-ancestor", sha, latest_tag])
            if before is None or before.returncode not in (0, 1):
                problems.append(f"{prefix}: cannot tell whether it predates {latest_tag}")
            elif before.returncode == 0:
                problems.append(
                    f"{prefix}: already in {latest_tag}, outside the "
                    f"{latest_tag}..HEAD window --check walks")
    return problems


# ── Parsing ──────────────────────────────────────────────────────────

def parse_commit(subject: str) -> Optional[Dict]:
    """Parse a conventional commit subject line."""
    m = COMMIT_RE.match(subject)
    if not m:
        return None
    return {
        "type": m.group("type"),
        "scope": m.group("scope") or "",
        "breaking": bool(m.group("breaking")),
        "desc": m.group("desc"),
    }


# ── changelog.d/ fragments (#2102) ──────────────────────────────────
#
# One file per change, assembled into a release section at release time
# (`--assemble`). A fragment is YAML front matter plus exactly one entry, in
# the shape `agent_output_metrics.iter_entries` reads:
#
#     ---
#     section: Added            # FRAGMENT_SECTIONS
#     topic: ci                 # grouping key at assembly (kebab-case)
#     issues: [2102]            # may be empty, never absent
#     breaking: true            # upgrading needs action; see _BREAKING_WORDS
#     created: 2026-09-26T15:40:00+08:00
#     ---
#     - **headline（scope；#2102）**：what changed, for whom.
#
# Assembly order is section → topic → created → filename: entries about one
# topic sit together, oldest first. Revising an UNRELEASED change means
# editing its fragment, not adding a second one — the release note states
# the net change since the last release.

FRAGMENT_DIR = "changelog.d"
FRAGMENT_README = "README.md"
# Keep a Changelog's section order; assembly emits them in this order.
FRAGMENT_SECTIONS = ("Added", "Changed", "Deprecated", "Removed", "Fixed", "Security")
FRAGMENT_KEYS = ("section", "topic", "issues", "created")
#: The one optional key; release_notes.py puts the true ones first.
BREAKING_KEY = "breaking"
#: A fragment that says one of these, or removes something, has to answer
#: `breaking: true` or `breaking: false`: left out, it would read as "no".
_BREAKING_WORDS = re.compile(r"breaking|不相容", re.IGNORECASE)
_HEADLINE_RE = re.compile(r"\A- (?:⚠️\s*)?\*\*(?P<text>.+?)\*\*", re.DOTALL)
#: "⚠️ Breaking：" and the like, redundant under a heading that says it.
_HEADLINE_PREFIX_RE = re.compile(r"\A(?:⚠️\s*)?(?:breaking(?:（[^）]*）)?\s*[：:—-]+\s*)?", re.IGNORECASE)
_TOPIC_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_FRONT_MATTER_RE = re.compile(r"\A---\n(?P<meta>.*?)\n---\n(?P<body>.*)\Z", re.DOTALL)


def _parse_created(value) -> Optional[datetime]:
    """A timezone-aware datetime, or None. YAML already turns an unquoted
    ISO timestamp into a datetime; a quoted one arrives as a string."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    else:
        return None
    return dt if dt.tzinfo is not None else None


def parse_fragment(text: str) -> Tuple[Optional[Dict], str, List[str]]:
    """Split a fragment into (meta, body, problems). ``meta`` is None when the
    front matter is missing or unparseable; ``problems`` lists every issue
    found, and ``meta["created"]`` is normalised to a datetime when valid."""
    import yaml  # pyyaml: the hooks install it; imported here so --check needs nothing
    from _lib_yaml_strict import strict_safe_load  # noqa: E402,PLC0415  (#4111: duplicate keys refused)

    text = text.replace("\r\n", "\n")
    fm = _FRONT_MATTER_RE.match(text)
    if not fm:
        return None, text, ["no front matter: the file must start with a '---' block "
                            f"carrying {', '.join(FRAGMENT_KEYS)}"]
    try:
        meta = strict_safe_load(fm.group("meta"))
    except yaml.YAMLError as exc:
        return None, fm.group("body"), [f"front matter is not valid YAML: {exc}"]
    if not isinstance(meta, dict):
        return None, fm.group("body"), ["front matter is not a mapping"]
    problems: List[str] = []
    missing = [k for k in FRAGMENT_KEYS if k not in meta]
    extra = sorted(str(k) for k in set(meta) - {*FRAGMENT_KEYS, BREAKING_KEY})
    if missing:
        problems.append(f"front matter lacks {', '.join(missing)}")
    if extra:
        problems.append(f"front matter has unknown key(s) {', '.join(extra)}")
    if "section" in meta and meta["section"] not in FRAGMENT_SECTIONS:
        problems.append(f"section {meta['section']!r} is not one of "
                        f"{', '.join(FRAGMENT_SECTIONS)}")
    if "topic" in meta and not (isinstance(meta["topic"], str)
                                and _TOPIC_RE.match(meta["topic"])):
        problems.append(f"topic {meta['topic']!r} is not kebab-case "
                        "([a-z0-9-], starting alphanumeric)")
    if BREAKING_KEY in meta and not isinstance(meta[BREAKING_KEY], bool):
        problems.append("breaking must be true or false")
    if "issues" in meta:
        vals = meta["issues"]
        if not isinstance(vals, list) or not all(
                isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in vals):
            problems.append("issues must be a list of issue numbers, e.g. [2102] (or [])")
    if "created" in meta:
        created = _parse_created(meta["created"])
        if created is None:
            problems.append("created must be an ISO 8601 timestamp with a UTC offset, "
                            "e.g. 2026-09-26T15:40:00+08:00 (`date -Iseconds`)")
        else:
            meta["created"] = created
    return meta, fm.group("body"), problems


def lint_fragment(path: Path, cap: int = ENTRY_CAP) -> List[str]:
    """Every problem with one fragment file (empty list = clean)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [f"could not read: {exc}"]
    meta, body, problems = parse_fragment(text)
    lines = split_lines(body)
    entries = list(iter_entries(lines, 1))
    if len(entries) != 1:
        problems.append(f"body must hold exactly one top-level '- ' entry, found "
                        f"{len(entries)} (one change per fragment)")
        return problems
    first_line, entry = entries[0]
    start = first_line - 1
    end = start + entry.count("\n") + 1
    if any(ln.strip() for ln in lines[:start] + lines[end:]):
        problems.append("text outside the entry: the body must be the one '- ' bullet "
                        "and its indented continuation lines")
    if meta is not None and BREAKING_KEY not in meta and (
            _BREAKING_WORDS.search(entry) or meta.get("section") == "Removed"):
        problems.append("says breaking (or removes something) without saying so in the front matter: "
                        "add `breaking: true` when someone who uses a released image, chart, tool, "
                        "rule pack, tenant config or API must act to upgrade, else `breaking: false`")
    if meta is not None and is_breaking(meta) and not _HEADLINE_RE.match(entry):
        problems.append("a breaking entry must start with `- **headline**`: the release notes "
                        "may show only that")
    if cap and len(entry) > cap:
        problems.append(f"entry is {len(entry)} chars, over the {cap}-char cap; keep the "
                        "conclusions here and move measurements to the PR body or an issue")
    return problems


def is_breaking(meta: Dict) -> bool:
    return meta.get(BREAKING_KEY) is True


def entry_of(body: str) -> str:
    """The one entry of a clean fragment's body."""
    return next(iter_entries(split_lines(body), 1))[1]


def headline(entry: str) -> str:
    """The bold lead of an entry, without a leading "⚠️ Breaking："."""
    m = _HEADLINE_RE.match(entry)
    text = m.group("text") if m else entry
    return " ".join(_HEADLINE_PREFIX_RE.sub("", text, count=1).split())


def absolute_links(markdown: str, revision: str) -> str:
    """Repo-relative links as GitHub URLs at *revision*: a Release text and a
    downloaded file have no directory to resolve them against."""
    from _github_repo import GITHUB_REPO  # noqa: E402,PLC0415
    return re.sub(r"\]\((?:\.\./)*(?=(?:docs|scripts|helm|components|rule-packs|try-local)/)",
                  f"](https://github.com/{GITHUB_REPO}/blob/{revision}/", markdown)


def in_order(fragments: List) -> List:
    """Section, then topic, then created; each has ``.name``/``.meta``."""
    return sorted(fragments, key=lambda f: (FRAGMENT_SECTIONS.index(f.meta["section"]),
                                            f.meta["topic"], f.meta["created"], f.name))


def breaking_of(fragments: List) -> List:
    """The breaking ones, by topic: that is what a reader looks for."""
    return sorted((f for f in fragments if is_breaking(f.meta)),
                  key=lambda f: (f.meta["topic"], f.meta["created"], f.name))


def assemble(fragments: List) -> str:
    """The fragments as markdown: the breaking ones first, then by section."""
    out: List[str] = []
    ordered = in_order(fragments)
    groups = [("不相容的變更", breaking_of(fragments))]
    groups += [(s, [f for f in ordered if f.meta["section"] == s and not is_breaking(f.meta)])
               for s in FRAGMENT_SECTIONS]
    for title, group in groups:
        topic = None
        if group:
            out += [f"### {title}", ""]
        for f in group:
            if f.meta["topic"] != topic:
                topic = f.meta["topic"]
                out += [f"<!-- topic: {topic} -->", ""]
            out += [f.entry.rstrip("\n"), ""]
    return "\n".join(out).rstrip("\n") + "\n" if out else ""


def fragment_paths(root: Path) -> List[Path]:
    """The fragments under ``root/changelog.d`` (README excluded), sorted."""
    d = root / FRAGMENT_DIR
    if not d.is_dir():
        return []
    return sorted(p for p in d.glob("*.md") if p.name != FRAGMENT_README)


class _Fragment(NamedTuple):
    name: str
    meta: Dict
    entry: str


def assemble_fragments(paths: List[Path]) -> Tuple[str, List[str], List[str]]:
    """Render fragments as release-section markdown.

    Returns (markdown, problems, notes). A fragment with problems is left
    out and named in ``problems``; ``notes`` are advisories (one issue
    spread over several fragments) that never fail anything.
    """
    problems: List[str] = []
    found: List[_Fragment] = []
    for p in paths:
        broken = lint_fragment(p, cap=0)
        if broken:
            problems += [f"{p}: {i}" for i in broken]
            continue
        meta, body, _ = parse_fragment(p.read_text(encoding="utf-8"))
        found.append(_Fragment(p.name, meta, entry_of(body)))
    by_issue: Dict[int, List[str]] = defaultdict(list)
    for f in in_order(found):
        for n in f.meta["issues"]:
            by_issue[n].append(f.name)
    notes = [f"note: issue #{n} has {len(names)} fragments ({', '.join(names)}); "
             "if they describe one unreleased change, merge them into one"
             for n, names in sorted(by_issue.items()) if len(names) > 1]
    return assemble(found), problems, notes


# ── Main ─────────────────────────────────────────────────────────────

def check_commits(since: Optional[str]) -> int:
    """--check: 1 when a commit subject since *since* (default: the latest
    tag) is not conventional and not excused in .changelog-lint-ignore."""
    latest = get_latest_tag()
    since_ref = since or latest
    print(f"Using latest tag: {since_ref}" if since_ref and not since else
          f"Starting from {since_ref}" if since_ref else "No tags found, reading all commits",
          file=sys.stderr)
    ignored = load_ignored_commits()
    # An ignore entry the latest tag has moved past is dead (#5021). Judged
    # against the latest tag whatever --since says: that is the window every
    # hook and CI run walks.
    stale = stale_ignored_commits(ignored, latest)
    if stale:
        print(f"❌ {len(stale)} stale .changelog-lint-ignore entr"
              f"{'y' if len(stale) == 1 else 'ies'} (delete the line):", file=sys.stderr)
        for line in stale:
            print(f"  {line}", file=sys.stderr)
    commits = get_commits_since(since_ref)
    if not commits:
        print("No commits found since reference point.", file=sys.stderr)
        return EXIT_VIOLATION if stale else EXIT_OK
    excused: List[Tuple[str, str]] = []
    failures: List[Tuple[str, str]] = []
    for sha, subject in commits:
        if parse_commit(subject):
            continue
        low = sha.lower()
        hit = any(low.startswith(p) or p.startswith(low) for p in ignored)
        (excused if hit else failures).append((sha, subject))
    if excused:
        print(f"ℹ️  {len(excused)} non-conventional commit(s) skipped via .changelog-lint-ignore:",
              file=sys.stderr)
        for sha, subject in excused:
            print(f"  {sha} {subject}", file=sys.stderr)
    if failures:
        print(f"\n❌ {len(failures)} non-conventional commits:", file=sys.stderr)
        for sha, subject in failures:
            print(f"  {sha} {subject}", file=sys.stderr)
        return EXIT_VIOLATION
    if stale:
        return EXIT_VIOLATION
    print(f"✅ All {len(commits)} commits follow conventional format", file=sys.stderr)
    return EXIT_OK


def main() -> int:
    """CLI entry point."""
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Lint or assemble changelog.d/ fragments; check commit subjects")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify that every commit subject since the latest tag follows the conventional format",
    )
    parser.add_argument(
        "--fragments",
        nargs="*",
        metavar="PATH",
        help=f"Lint {FRAGMENT_DIR}/ fragments (front matter, one entry, the per-entry "
             f"cap); defaults to every fragment in {FRAGMENT_DIR}/",
    )
    parser.add_argument(
        "--assemble",
        action="store_true",
        help=f"Print the {FRAGMENT_DIR}/ fragments as release-section markdown "
             "(the breaking ones, then by section, topic and created); "
             "--fragments PATH picks them",
    )
    parser.add_argument(
        "--since",
        metavar="REF",
        help="--check: start from this tag or commit (default: the latest tag)",
    )
    parser.add_argument(
        "--cap",
        type=non_negative_int,
        default=ENTRY_CAP,
        metavar="N",
        help=f"--fragments: max characters of one entry (default {ENTRY_CAP}; 0 disables)",
    )
    args = parser.parse_args()
    fragments = args.assemble or args.fragments is not None
    if args.check == fragments:
        parser.error("one of --check, --fragments or --assemble is required")
    if args.check:
        return check_commits(args.since)

    repo_root = Path(__file__).resolve().parents[3]
    paths = ([Path(t) for t in dict.fromkeys(args.fragments)]
             if args.fragments else fragment_paths(repo_root))
    paths = [p for p in paths if p.name != FRAGMENT_README]
    # #3276: the shared judgement of a caller-given path, every one named.
    # "any" then a regular file — what `is_file()` asked: "file" would
    # also open it, and a fragment that does not open is the lint's
    # finding (rc 1), not this refusal.
    flag = "--fragments" if args.fragments else None
    problems = [classify_path(p, "any", lang="en", flag=flag) for p in paths]
    bad = [pr.message if pr is not None
           else f"{f'{flag} ' if flag else ''}{safe_label(str(p))}: not a regular file"
           for p, pr in zip(paths, problems) if pr is not None or not p.is_file()]
    if bad:
        for message in bad:
            print(f"ERROR: not a readable file: {message}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    if args.assemble:
        markdown, broken, notes = assemble_fragments(paths)
        for line in broken + notes:
            print(line, file=sys.stderr)
        print(markdown, end="")
        return EXIT_VIOLATION if broken else EXIT_OK
    issues = [f"{p}: {i}" for p in paths for i in lint_fragment(p, args.cap)]
    if issues:
        print(f"❌ {len(issues)} changelog fragment issue(s):")
        for issue in issues:
            print(f"  {issue}")
        return EXIT_VIOLATION
    print(f"✅ {len(paths)} changelog fragment(s) clean")
    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
