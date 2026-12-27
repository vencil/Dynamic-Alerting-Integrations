#!/usr/bin/env python3
"""Generate CHANGELOG draft entries from conventional commits.

Usage:
    # Draft from last tag to HEAD
    generate_changelog.py

    # Draft from specific tag
    generate_changelog.py --since v1.12.0

    # Draft with version label
    generate_changelog.py --version v1.13.0

    # Output as markdown file
    generate_changelog.py --version v1.13.0 -o changelog-draft.md

    # Check mode: verify all commits since tag follow conventional format
    generate_changelog.py --check

    # changelog.d/ fragments (#2102): lint them, or print them assembled
    generate_changelog.py --fragments [PATH ...]
    generate_changelog.py --assemble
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
from _lib_io import write_operator_output_or_die  # noqa: E402  (#3107 ③c)
from _lib_validation import operator_file_type  # noqa: E402  (#3107 ③c)
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_io import safe_label  # noqa: E402  (#3276)
from _lib_paths import classify_path  # noqa: E402  (#3276)
# ⛔ ONE base resolver for the whole repo. This file used to carry a second
# one (`default_cap_base` + `_ref_exists`), and the two disagreed in the
# direction nothing can notice: off a PR run the local one answered "HEAD",
# so the growth cap below measured the working tree against a commit that
# ALREADY CONTAINED the entry — 0 growth, green forever — while every other
# diff-aware lint fell back to `origin/main` and died loudly when that ref
# was missing. One repo, two base resolutions, one fail-closed and one
# fail-open: #1894 and #1903 both went green under `make pr-preflight` and
# turned three CI jobs red on that single asymmetry.
sys.path.insert(0, os.path.join(_THIS_DIR, '..', 'lint'))
from _lint_helpers import DiffBaseMissingError, resolve_diff_base_ref  # noqa: E402
# ⛔ One ruler. `agent_output_metrics` is the tool that MEASURED the changelog
# (entry definition, cap); the lint below must count with the same functions
# or "over the cap" here and "over the cap" there will drift apart.
from agent_output_metrics import (  # noqa: E402
    DEFAULT_CAP as ENTRY_CAP,
    iter_entries,
    non_negative_int,
    section_lines,
    split_lines,
)

# ── Constants ────────────────────────────────────────────────────────

# Conventional commit type → display section
TYPE_SECTIONS: Dict[str, str] = {
    "feat": "Features",
    "fix": "Bug Fixes",
    "perf": "Performance",
    "refactor": "Refactoring",
    "docs": "Documentation",
    "test": "Tests",
    "build": "Build & Dependencies",
    "ci": "CI/CD",
    "chore": "Chores",
    "style": "Style",
    "revert": "Reverts",
}

# Emoji prefixes matching existing CHANGELOG style
TYPE_EMOJI: Dict[str, str] = {
    "feat": "🏷️",
    "fix": "🐛",
    "perf": "📈",
    "refactor": "♻️",
    "docs": "📝",
    "test": "📊",
    "build": "📦",
    "ci": "🔧",
    "chore": "🔧",
}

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


# ── Formatting ───────────────────────────────────────────────────────

def format_changelog(
    grouped: Dict[str, List[Dict]],
    version: str,
    breaking: List[Dict],
) -> str:
    """Format grouped commits into CHANGELOG markdown."""
    lines = []
    lines.append(f"## [{version}] — TITLE (DATE)")
    lines.append("")
    lines.append("ONE-LINE SUMMARY")
    lines.append("")

    # Breaking changes first
    if breaking:
        lines.append("### ⚠️ Breaking Changes")
        lines.append("")
        for c in breaking:
            scope = f"**{c['scope']}**: " if c["scope"] else ""
            lines.append(f"- {scope}{c['desc']}")
        lines.append("")

    # Grouped sections
    for commit_type, section_name in TYPE_SECTIONS.items():
        if commit_type not in grouped:
            continue
        emoji = TYPE_EMOJI.get(commit_type, "")
        header = f"### {emoji} {section_name}" if emoji else f"### {section_name}"
        lines.append(header)
        lines.append("")

        # Sub-group by scope
        by_scope: Dict[str, List[str]] = defaultdict(list)
        for c in grouped[commit_type]:
            by_scope[c["scope"]].append(c["desc"])

        if len(by_scope) == 1 and "" in by_scope:
            # No scopes, flat list
            for desc in by_scope[""]:
                lines.append(f"- {desc}")
        else:
            for scope, descs in sorted(by_scope.items()):
                if scope:
                    lines.append(f"- **{scope}**:")
                    for desc in descs:
                        lines.append(f"  - {desc}")
                else:
                    for desc in descs:
                        lines.append(f"- {desc}")
        lines.append("")

    return "\n".join(lines)


# ── CHANGELOG Lint ───────────────────────────────────────────────────

def lint_changelog(changelog_path: str = "CHANGELOG.md") -> List[str]:
    """Lint the existing CHANGELOG.md for format issues.

    Checks:
    - Each version header has semver format [vX.Y.Z...]
    - Date format is YYYY-MM-DD in parenthetical suffix (released sections only)
    - Each section has at least one ### subsection
    - No duplicate section entries
    Returns list of issue strings (empty = clean).

    ⛔ `## [Unreleased]` counts as a section (#1765). It did not, because the
    header pattern was semver-only and every check below was gated on having
    seen a version — so the one section every PR actually edits (here: the top
    ~1250 lines) was structurally invisible. Two measured holes: deleting all
    of its `###` subheadings, and a second `## [Unreleased]` heading, both
    linted clean.

    ⛔ Repeated subsection names within one section are NOT an issue. Each PR
    prepends its own block, so a second `### Fixed` under Unreleased is the
    convention working; `CHANGELOG.md`'s own header comment puts condensation
    at release time.
    """
    from pathlib import Path
    path = Path(changelog_path)
    if not path.exists():
        return [f"{changelog_path} not found"]

    content = path.read_text(encoding="utf-8")
    # ⛔ Not `splitlines()`: it also breaks on U+2028 / U+2029, so one source
    # line could forge headings (blind review, PR-C). Same splitter as the
    # section reader in agent_output_metrics.
    lines = split_lines(content)
    issues: List[str] = []
    seen_versions: Dict[str, int] = {}
    current_version: Optional[str] = None
    has_subsection = False
    has_content = False

    # ⛔ The `v` is REQUIRED on a released heading, because
    # `bump_docs._RELEASED_CHANGELOG_HEADING` requires it to decide which part
    # of the file is frozen history. `## [2.10.0]` linted clean here while
    # bump_docs treated it as live in-flight content and would rewrite the
    # version strings inside it. One predicate, two tools, same answer.
    # ⛔ The `v` stays outside the capture: issue text says `[2.9.0]`, and a
    # test pins that. Widening a pattern is also a chance to change what it
    # captures — those are two different edits.
    semver_re = re.compile(
        r"^\#\# \[(?:(Unreleased)|v(\d+\.\d+\.\d+(?:-[a-zA-Z0-9._-]+)?))\]"
    )
    # ⛔ Anything shaped like a section heading but NOT recognised above. Every
    # check here is gated on having entered a section, so an unrecognised
    # heading does not fail — it makes its whole section invisible, silently.
    # `## [Unrelesed]` (typo) and `## [2.10.0]` (missing `v`, which
    # `bump_docs._RELEASED_CHANGELOG_HEADING` requires) both linted clean.
    # ⛔ `^##\s` not `^## \[`: `##  [Unreleased]` (two spaces) matched
    # neither pattern, so the section vanished from BOTH this lint and the
    # entry cap with no output at all (blind review, PR-C).
    heading_re = re.compile(r"^##\s")
    date_re = re.compile(r"\((\d{4}-\d{2}-\d{2})\)")
    subsection_re = re.compile(r"^### ")
    # Fence tracking: without it a fenced example of changelog markup is read
    # as real structure — in both directions (a fenced `## [Unreleased]` was
    # reported as a duplicate, a fenced `### Fixed` satisfied a section that
    # had none).
    fence_re = re.compile(r"^\s*(```|~~~)")

    def close_section():
        # An EMPTY `## [Unreleased]` is the shape release wrap-up leaves
        # behind after cutting the section into `## [vX.Y.Z]`. Demanding a
        # `###` there would make the gate red on the release commit itself.
        # ⛔ The exemption is Unreleased-only: a RELEASED section with nothing
        # under it is a defect in its own right, and an existing test pins it.
        if current_version is None or has_subsection:
            return
        if current_version == "Unreleased" and not has_content:
            return
        issues.append(
            f"L{seen_versions[current_version]}: [{current_version}] "
            f"has no ### subsections"
        )

    in_fence = False
    for i, line in enumerate(lines, 1):
        if fence_re.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        vm = semver_re.match(line)
        if vm:
            close_section()
            ver = vm.group(1) or vm.group(2)
            if ver in seen_versions:
                issues.append(
                    f"L{i}: duplicate version [{ver}] "
                    f"(first at L{seen_versions[ver]})"
                )
            seen_versions[ver] = i
            current_version = ver
            has_subsection = False
            has_content = False

            # Check date — released sections only. An Unreleased section has
            # no date by definition; demanding one would make the common case
            # permanently red, which is how a gate gets switched off.
            if ver != "Unreleased" and not date_re.search(line):
                issues.append(f"L{i}: [{ver}] missing date (YYYY-MM-DD)")
            continue

        if heading_re.match(line):
            issues.append(
                f"L{i}: {line.strip()[:60]} is not a recognised section "
                f"heading — expected [Unreleased] or [vX.Y.Z]; everything "
                f"under it is unchecked"
            )
            continue

        if current_version:
            if subsection_re.match(line):
                has_subsection = True
            if line.strip() and not line.lstrip().startswith("<!--"):
                has_content = True

    close_section()
    return issues


# ── Entry cap (new entries only) ────────────────────────────────────

CAP_SECTION = "Unreleased"


def _section_size(text: str, section: str) -> Optional[Tuple[int, int]]:
    """(characters, top-level entries) of ``## [section]``; None when absent.
    Characters are the heading line plus the whole block (text appended to
    the heading line itself counts too); entries are counted by
    ``agent_output_metrics.iter_entries``, so a `- ` inside a column-0 fence
    is code, not a new entry."""
    found = section_lines(text, section)
    if found is None:
        return None
    heading_no, block = found
    heading = split_lines(text)[heading_no - 1]
    return len("\n".join([heading] + block)), sum(1 for _ in iter_entries(block, heading_no + 1))


def lint_entry_caps(
    text: str,
    base_text: Optional[str],
    cap: int = ENTRY_CAP,
    section: str = CAP_SECTION,
    base_label: str = "the base",
) -> List[str]:
    """Cap how much ``## [section]`` GROWS over the base, per new entry.

    ``growth`` = the section's characters minus the base's; ``new`` = its
    entries minus the base's. The section may grow by ``cap`` per new entry,
    and by ``cap`` in total when it adds none (so a legacy entry may be
    corrected or extended a little, but not fattened). One finding, or none.

    This deliberately does NOT match entries to each other. Five review
    rounds of "which entry is new" found a hole in every version: each
    exemption (same headline, similar headline, same tail, structural line)
    was a splitter, and the matching machinery itself grew bugs. Growth of
    the section has no exemptions inside the section. Boundaries, stated
    rather than defended: deleting old text credits new text (the section
    did not grow); every extra top-level bullet buys ``cap`` more, even an
    empty one or one inside an HTML comment; text placed in a released
    section or above the heading is not this section. All of these are in
    plain sight in the diff, which is where a reviewer catches them.
    """
    head = _section_size(text, section)
    if head is None:
        return []
    head_chars, head_entries = head
    if base_text is None:
        base_chars, base_entries = 0, 0          # no base at all: everything is growth
    else:
        base = _section_size(base_text, section)
        if base is None:
            # ⛔ The base has the file but not the section (a heading typo
            # being fixed; wrap-up here always leaves an empty [Unreleased],
            # so that case is hypothetical): judged against zero, a
            # one-character diff was reported as ~4.5k chars of growth with
            # 3 new entries. The caller prints the notice.
            return []
        base_chars, base_entries = base
    growth = head_chars - base_chars
    new = max(head_entries - base_entries, 0)
    allowed = cap * max(new, 1)
    if growth <= allowed:
        return []
    return [
        f"[{section}] grew by {growth} chars over {base_label} with {new} new "
        f"entr{'y' if new == 1 else 'ies'} (allowed {allowed} = {cap} per new entry, "
        f"or {cap} in total with none); keep the conclusions in the changelog and "
        f"move the measurements to the PR body or an issue comment"
    ]


def _git_show(ref: str, path: str) -> Optional[str]:
    """Contents of ``path`` at ``ref``; None when git cannot produce it
    (not a repo, ref unknown, file absent at that ref)."""
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        if top.returncode != 0:
            return None
        rel = Path(path).resolve().relative_to(Path(top.stdout.strip()).resolve())
        r = subprocess.run(
            ["git", "show", f"{ref}:{rel.as_posix()}"],
            capture_output=True, timeout=60,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return r.stdout.decode("utf-8", errors="replace")


# ── [Unreleased] freeze (#2102) ─────────────────────────────────────

def lint_unreleased_frozen(
    text: str,
    base_text: Optional[str],
    section: str = CAP_SECTION,
    base_label: str = "the base",
) -> List[str]:
    """Refuse any NEW top-level entry in ``## [section]`` over the base.

    In-flight entries live in ``changelog.d/`` fragments (#2102): every PR
    appending to the same few ``###`` blocks of one file is what made any
    two PRs conflict. The section may still shrink or be corrected in place
    (the growth cap above bounds that); it may not gain an entry. Skipped,
    like the cap, when either side has no such section.
    """
    head = _section_size(text, section)
    if head is None or base_text is None:
        return []
    base = _section_size(base_text, section)
    if base is None:
        return []
    new = head[1] - base[1]
    if new <= 0:
        return []
    return [
        f"[{section}] gained {new} entr{'y' if new == 1 else 'ies'} over "
        f"{base_label}; [{section}] is frozen — write the entry as a fragment "
        f"in {FRAGMENT_DIR}/ instead (format: {FRAGMENT_DIR}/{FRAGMENT_README})"
    ]


# ── changelog.d/ fragments (#2102) ──────────────────────────────────
#
# One file per change, assembled into a release section at release time
# (`--assemble`). A fragment is YAML front matter plus exactly one entry, in
# the same shape `agent_output_metrics.iter_entries` counts in CHANGELOG.md:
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

def main() -> int:
    """CLI entry point: Generate CHANGELOG draft entries from conventional commits."""
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description="Generate CHANGELOG draft from conventional commits"
    )
    parser.add_argument(
        "--since",
        help="Git ref (tag/commit) to start from (default: latest tag)",
    )
    parser.add_argument(
        "--version",
        default="UNRELEASED",
        help="Version label for the changelog section",
    )
    parser.add_argument(
        "-o", "--output",
        # #3107 ③c: the draft is this mode's only stdout document, so `-`
        # is stdout (the operator entry); an empty value is refused.
        type=operator_file_type(),
        help="Write output to file instead of stdout",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check mode: verify all commits follow conventional format",
    )
    parser.add_argument(
        "--lint",
        nargs="*",
        metavar="PATH",
        # ⛔ Takes paths so the pre-commit hook can pass the files it matched.
        # Hardcoding CHANGELOG.md here made the hook's `files:` pattern a lie:
        # it also matches CHANGELOG-archive.md, and editing that would have run
        # a check that never opened it (#1765).
        help="Lint changelog file format (semver/Unreleased headers, dates, "
             "subsections) and cap how much [Unreleased] grows over the base per "
             "new entry; defaults to CHANGELOG.md",
    )
    parser.add_argument(
        "--cap",
        type=non_negative_int,
        default=ENTRY_CAP,
        metavar="N",
        help=f"Max characters [Unreleased] may grow over the base per new entry in "
             f"--lint (default {ENTRY_CAP}; 0 disables); with no new entry the whole "
             f"section may grow by at most that.",
    )
    parser.add_argument(
        "--base",
        metavar="REF",
        help="Git ref that decides which entries are new (default: the "
             "repo's shared diff base — $LINT_DIFF_BASE, else "
             "origin/$GITHUB_BASE_REF on a PR run, else origin/main)",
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
             "(the breaking ones, then by section, topic and created)",
    )
    args = parser.parse_args()

    # #4054: only the draft mode writes -o. Every other mode used to take
    # it and write nothing there — rc 0 and no file, the shape #1650 closed
    # in generate-routes.
    if args.output is not None:
        mode = next((name for name, on in (
            ("--assemble", args.assemble),
            ("--fragments", args.fragments is not None),
            ("--lint", args.lint is not None),
            ("--check", args.check)) if on), None)
        if mode is not None:
            print(f"ERROR: -o/--output is not read by {mode}: only the draft "
                  f"mode (no mode flag) writes it; drop -o, or redirect "
                  f"standard output", file=sys.stderr)
            return EXIT_CALLER_ERROR

    # Fragment lint / assembly (#2102).
    if args.fragments is not None or args.assemble:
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
            markdown, problems, notes = assemble_fragments(paths)
            for line in problems + notes:
                print(line, file=sys.stderr)
            print(markdown, end="")
            return EXIT_VIOLATION if problems else EXIT_OK
        issues = [f"{p}: {i}" for p in paths for i in lint_fragment(p, args.cap)]
        if issues:
            print(f"❌ {len(issues)} changelog fragment issue(s):")
            for issue in issues:
                print(f"  {issue}")
            return EXIT_VIOLATION
        print(f"✅ {len(paths)} changelog fragment(s) clean")
        return EXIT_OK

    # Lint mode — validate existing changelog format. ⛔ `is not None`: bare
    # `--lint` yields an empty list, which is falsy.
    if args.lint is not None:
        # ⛔ De-duplicated: pre-commit can hand the same path twice, and the
        # issue count is what an operator acts on.
        targets = list(dict.fromkeys(args.lint or ["CHANGELOG.md"]))
        issues = []
        for target in targets:
            # ⛔ `_lib_exitcodes` splits these: a bad path or an unreadable
            # file is the CALLER's error (2), not a finding the user must act
            # on in the file (1). An uncaught traceback used to exit 1 too,
            # indistinguishable from "this changelog has one issue" (since
            # #3090 a crash exits 2 via _lib_exitcodes — still a traceback,
            # not the named one-line caller error below).
            p = Path(target)
            # #3276: the shared judgement of a caller-given path.
            problem = classify_path(target, "file", lang="en", flag="--lint")
            if problem is not None:
                print(f"ERROR: not a readable file: {problem.message}", file=sys.stderr)
                return EXIT_CALLER_ERROR
            try:
                found = lint_changelog(target)
            except (OSError, UnicodeDecodeError) as exc:
                print(f"ERROR: could not read {target}: {exc}", file=sys.stderr)
                return EXIT_CALLER_ERROR
            issues += [f"{target}: {i}" for i in found]
            if args.cap == 0:
                print(f"notice: --cap 0, the new-entry cap is off for {target}")
            if args.cap > 0:
                try:
                    if args.base:
                        base = base_label = args.base
                    else:
                        # Diff against the merge base, named after the ref
                        # it came from so the message still says which
                        # branch the cap measured against (#2205).
                        ref, base = resolve_diff_base_ref()
                        base_label = ref if base == ref else f"{ref} (merge base {base[:12]})"
                except DiffBaseMissingError as exc:
                    # ⛔ rc 2, never a fallback to HEAD: a cap judged against
                    # a commit that already contains the entry is a cap that
                    # silently does not exist, and its green run is
                    # indistinguishable from a real one. "cannot measure"
                    # and "measured, nothing wrong" must stay separable.
                    msg = (f"ERROR: the [{CAP_SECTION}] growth cap has no "
                           f"base.\n{exc}")
                    # Both streams on purpose: validate_all's runner shows
                    # stdout only, the hook shows both.
                    print(msg)
                    print(msg, file=sys.stderr)
                    return EXIT_CALLER_ERROR
                base_text = _git_show(base, target)
                try:
                    text = p.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    print(f"ERROR: could not read {target}: {exc}", file=sys.stderr)
                    return EXIT_CALLER_ERROR
                if section_lines(text, CAP_SECTION) is None:
                    pass   # nothing to cap (CHANGELOG-archive.md has no [Unreleased] by design)
                elif base_text is None or section_lines(base_text, CAP_SECTION) is None:
                    # stdout on purpose: validate_all's runner shows stdout only.
                    # Skipped, not "everything is new": a first commit, a
                    # renamed file or a base without the section would be
                    # judged against zero, and a real changelog of
                    # legacy-sized entries is always over.
                    what = "not found" if base_text is None else f"has no [{CAP_SECTION}] section"
                    print(f"notice: {target} {what} at {base_label}; the "
                          f"[{CAP_SECTION}] growth cap has no base and is skipped")
                else:
                    issues += [f"{target}: {i}" for i in
                               lint_entry_caps(text, base_text, args.cap, base_label=base_label)]
                    issues += [f"{target}: {i}" for i in
                               lint_unreleased_frozen(text, base_text, base_label=base_label)]
        if issues:
            print(f"❌ {len(issues)} changelog format issue(s):")
            for issue in issues:
                print(f"  {issue}")
            return EXIT_VIOLATION
        print(f"✅ changelog format is clean ({', '.join(targets)})")
        return EXIT_OK

    # Determine starting point
    since_ref = args.since
    if not since_ref:
        since_ref = get_latest_tag()
        if since_ref:
            print(f"Using latest tag: {since_ref}", file=sys.stderr)
        else:
            print("No tags found, reading all commits", file=sys.stderr)

    # --check: an ignore entry the latest tag has moved past is dead (#5021).
    # Judged against get_latest_tag() whatever --since says: that is the
    # window every hook and CI run walks.
    stale: List[str] = []
    if args.check:
        stale = stale_ignored_commits(load_ignored_commits(), get_latest_tag())
        if stale:
            print(f"❌ {len(stale)} stale .changelog-lint-ignore entr"
                  f"{'y' if len(stale) == 1 else 'ies'} (delete the line):",
                  file=sys.stderr)
            for line in stale:
                print(f"  {line}", file=sys.stderr)

    # Get commits
    commits = get_commits_since(since_ref)
    if not commits:
        print("No commits found since reference point.", file=sys.stderr)
        return EXIT_VIOLATION if stale else EXIT_OK

    print(f"Found {len(commits)} commits", file=sys.stderr)

    # Parse
    grouped: Dict[str, List[Dict]] = defaultdict(list)
    breaking: List[Dict] = []
    non_conventional: List[Tuple[str, str]] = []

    for sha, subject in commits:
        parsed = parse_commit(subject)
        if parsed:
            grouped[parsed["type"]].append(parsed)
            if parsed["breaking"]:
                breaking.append(parsed)
        else:
            non_conventional.append((sha, subject))

    # Check mode
    if args.check:
        # Filter out commits listed in .changelog-lint-ignore (if any).
        # This is the escape hatch for squash-merge artifacts on main
        # that can't be rewritten without dangerous history rewrite.
        ignored_prefixes = load_ignored_commits()
        ignored_found: List[Tuple[str, str]] = []
        real_failures: List[Tuple[str, str]] = []
        for sha, subject in non_conventional:
            sha_lower = sha.lower()
            if any(
                sha_lower.startswith(p) or p.startswith(sha_lower)
                for p in ignored_prefixes
            ):
                ignored_found.append((sha, subject))
            else:
                real_failures.append((sha, subject))
        if ignored_found:
            print(
                f"ℹ️  {len(ignored_found)} non-conventional commit(s) "
                f"skipped via .changelog-lint-ignore:",
                file=sys.stderr,
            )
            for sha, subject in ignored_found:
                print(f"  {sha} {subject}", file=sys.stderr)
        if real_failures:
            print(
                f"\n❌ {len(real_failures)} non-conventional commits:",
                file=sys.stderr,
            )
            for sha, subject in real_failures:
                print(f"  {sha} {subject}", file=sys.stderr)
            return EXIT_VIOLATION
        if stale:
            return EXIT_VIOLATION
        print(f"✅ All {len(commits)} commits follow conventional format", file=sys.stderr)
        return EXIT_OK

    # Generate
    output = format_changelog(grouped, args.version, breaking)

    # Append non-conventional commits as uncategorized
    if non_conventional:
        output += "\n### Uncategorized\n\n"
        for sha, subject in non_conventional:
            output += f"- {sha} {subject}\n"
        output += "\n"

    # Stats
    stats = ", ".join(
        f"{TYPE_SECTIONS.get(t, t)}: {len(cs)}"
        for t, cs in sorted(grouped.items())
        if cs
    )
    output += f"<!-- Stats: {len(commits)} commits ({stats}) -->\n"

    if args.output:
        # #1641: an unwritable -o is rc=2 + one line, not a traceback at rc=1.
        write_operator_output_or_die(args.output, output, flag="-o/--output")
        print(f"Written to {args.output}", file=sys.stderr)
    else:
        print(output)

    return EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
