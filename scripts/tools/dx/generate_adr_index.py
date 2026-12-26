#!/usr/bin/env python3
"""generate_adr_index.py — Auto-render the ADR index tables.

Discovers `docs/adr/[0-9][0-9][0-9]-*.md` (ZH primary; `.en.md` siblings excluded),
parses each ADR's frontmatter `title` + `## 狀態` H2 block, and renders a Markdown table
between the `<!-- ADR_INDEX_START -->` / `<!-- ADR_INDEX_END -->` sentinels in each target:
`docs/architecture-and-design.md`, `docs/adr/README.md` and `docs/adr/README.en.md` (the
EN table takes title and link from the `.en.md` sibling when there is one). `--target`
renders a single ZH target instead.

The table is ordered by number, for looking an ADR up. What to read, and in which
order, is `reading:` in `docs/adr/topics.yaml`: the two READMEs get the reading guide
from it between `<!-- ADR_READING_START -->` / `<!-- ADR_READING_END -->`, and
`mkdocs.yml` its ADR nav, grouped by section. Every ADR must be listed there exactly
once.

Modes:
    --check   exit 1 if rendered output differs from current target file (drift gate)
    --write   apply the rendered table to the target file

Both modes first check that each ADR states one status in all the places it is
written (#2664), and exit 1 without writing when they disagree:
    - frontmatter `status:` — read by `generate_planning_index.py`
    - the `## 狀態` line   — read here, rendered into the index tables
    - the `.en.md` sibling's `## Status` line — read by no generator, so
      nothing else would notice it going stale
The two status lines are compared after normalising the name (`In Progress`
→ `in-progress`); the emoji is not compared. The frontmatter value is not
normalised: it must be spelled exactly as one of `generate_planning_index`'s
STATUSES, because the planning index silently skips an entry whose status is
not — so a missing `status:`, `status: Accepted` or a status name outside that
set (`Extended`) is a mismatch too, as is an `.en.md` without a readable
`## Status` line.

Only the first `**Name**` in each status block is read — the same one the
index table shows. A block that appends a later status after the first
(`**Accepted** → **Superseded**`) is read as the first. The emoji the index
shows is derived from that name (`_lib_adr_topics.STATUS_EMOJI`); an emoji
written in the ADR is skipped, not compared.

Topics (`docs/adr/topics.yaml`, read through `_lib_adr_topics`): the index is
grouped by topic. Every ADR must also keep the conventions
`_lib_adr_topics` describes (number in a topic's range and not above its
`issued`, file name derived from the English title, a one-line status in both
languages), and every topic's `issued` must be at least its highest existing
number and must not be lower than at the merge base with the diff base
(`$LINT_DIFF_BASE`, else `origin/$GITHUB_BASE_REF`, else `origin/main`; exit 2
when it does not resolve): numbers are never reissued. No number may be held
by two ADRs.
Both modes exit 1 without writing when one of these fails.

Why discovery-based (not hand-curated): each new ADR previously required a hub-doc edit
that was easy to forget. Several ADRs reached merge before any hub
cross-reference was added. Pre-commit drift gate kills that class of bug.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List

import yaml

# Reuse the atomic-write helper already shared by generate_doc_map.py /
# generate_tool_map.py. It defaults to `newline="\n"` (forces LF so the same
# regen run on Windows and Linux produces byte-identical output — without it,
# Path.write_text translates "\n" to os.linesep and Windows local invocations
# emit CRLF, creating noise diffs even though .gitattributes normalises on
# commit) and writes via a private tmp + os.replace, defending against FUSE
# Trap #60 mid-flush corruption.
_TOOLS_DX = Path(__file__).resolve().parent
sys.path.insert(0, str(_TOOLS_DX))
sys.path.insert(0, str(_TOOLS_DX.parent))
from _lib_yaml_strict import strict_safe_load  # noqa: E402  (#4111: duplicate keys refused)
from _lib_io import exit_on_output_write_error, output_write  # noqa: E402  (#2128)
from _lib_io import check_repo_artifact, write_repo_artifacts  # noqa: E402  (#3107 v2, #4250)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056: abbreviated flags refused)
# The frontmatter status vocabulary: the planning index's own set (#2664).
from generate_planning_index import STATUSES as PLANNING_STATUSES  # noqa: E402
import _lib_adr_topics as topics_lib  # noqa: E402  (#5054: topics, numbering, status line)
sys.path.insert(0, str(_TOOLS_DX.parent / "lint"))
from _lint_helpers import DiffBaseMissingError, resolve_diff_base_ref  # noqa: E402

# Make stdout tolerate non-ASCII on Windows shells (cp950, cp1252).
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

REPO_ROOT = Path(__file__).resolve().parents[3]
ADR_DIR = REPO_ROOT / "docs" / "adr"
TARGET_DOC = REPO_ROOT / "docs" / "architecture-and-design.md"
MKDOCS_YML = REPO_ROOT / "mkdocs.yml"
# (path, link prefix, language). Links are relative to the target's own directory.
DEFAULT_TARGETS = (
    (TARGET_DOC, "adr/", "zh"),
    (ADR_DIR / "README.md", "./", "zh"),
    (ADR_DIR / "README.en.md", "./", "en"),
    (MKDOCS_YML, "", "mkdocs"),
)
SENTINEL_START = "<!-- ADR_INDEX_START -->"
SENTINEL_END = "<!-- ADR_INDEX_END -->"
# The reading guide, in the two READMEs only: the sections of `reading:` in
# topics.yaml. The index table above stays by number, for looking an ADR up.
READING_START = "<!-- ADR_READING_START -->"
READING_END = "<!-- ADR_READING_END -->"
# The site nav (#4570): one entry per ADR in mkdocs.yml's nav, and the English
# label of each in the i18n plugin's `nav_translations`. Both are YAML comment
# lines; what sits between each pair is rewritten, indented like its START.
# The ADR items are grouped by the sections of the reading order (`reading:` in
# topics.yaml), so the site's previous/next links follow it.
NAV_BLOCK = ("ADR_NAV_START", "ADR_NAV_END")
NAV_EN_BLOCK = ("ADR_NAV_EN_START", "ADR_NAV_EN_END")

ADR_FILE_RE = re.compile(r"^(\d{3})-[a-z0-9\-]+\.md$")
TITLE_PREFIX_RE = re.compile(r"^ADR-\d+[:：]\s*")
# Capture the `## 狀態` block until the next `## ` heading or EOF.
STATUS_BLOCK_RE = re.compile(
    r"^##\s+狀態\s*\n(.*?)(?=^##\s|\Z)",
    re.DOTALL | re.MULTILINE,
)
# Match `**Status Name**`, after an optional emoji the older ADRs still write
# (✅/🟢/🟡/🔵/⛔/❌/🟠/⚪); the emoji is not read — the index derives its own.
STATUS_LINE_RE = re.compile(
    r"(?:[✅🟢🟡🔵⛔❌🟠⚪]\s*)?\*\*(?P<name>[A-Za-z][A-Za-z\- ]*?)\*\*"
)
# The `.en.md` sibling's status block, read with the same STATUS_LINE_RE.
EN_STATUS_BLOCK_RE = re.compile(
    r"^##\s+Status\s*\n(.*?)(?=^##\s|\Z)",
    re.DOTALL | re.MULTILINE,
)
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass(frozen=True)
class AdrEntry:
    number: str       # zero-padded "001"
    title: str        # bare title, with "ADR-NNN: " prefix stripped
    status_name: str  # e.g. "Accepted", "Proposed"
    rel_path: str     # relative to architecture-and-design.md, e.g. "adr/001-...-md"
    en_title: str = ""     # title from the `.en.md` sibling, "" when there is none
    en_filename: str = ""  # the `.en.md` sibling's name, "" when there is none
    fm_status: str = ""    # frontmatter `status:` as written, "" when absent
    en_status_name: str = ""  # the `.en.md` sibling's `## Status` name, "" when unreadable
    status_block: str = ""     # the `## 狀態` section, stripped
    en_status_block: str = ""  # the `.en.md` `## Status` section, stripped
    order_problems: "tuple[str, ...]" = ()  # breaks of `topics_lib.SECTIONS`, either file

    @property
    def status_emoji(self) -> str:
        """The index's emoji for this status, derived from its name."""
        return topics_lib.STATUS_EMOJI.get(_norm_status(self.status_name), "⚪")

    @property
    def filename(self) -> str:
        return self.rel_path.split("/", 1)[1]


class AdrParseError(ValueError):
    """Raised when an ADR cannot be parsed deterministically."""


def parse_adr(path: Path) -> AdrEntry:
    """Parse a single ZH ADR. Raises AdrParseError on malformed inputs."""
    text = path.read_text(encoding="utf-8")

    fm = FRONTMATTER_RE.match(text)
    if not fm:
        raise AdrParseError(f"{path.name}: missing YAML frontmatter")
    try:
        meta = strict_safe_load(fm.group(1)) or {}
    except yaml.YAMLError as e:
        raise AdrParseError(f"{path.name}: frontmatter YAML parse error: {e}") from e

    title_raw = (meta.get("title") or "").strip()
    if not title_raw:
        raise AdrParseError(f"{path.name}: frontmatter `title` missing or empty")
    title = TITLE_PREFIX_RE.sub("", title_raw).strip()

    name_match = ADR_FILE_RE.match(path.name)
    if not name_match:
        raise AdrParseError(
            f"{path.name}: filename does not match NNN-kebab-case.md pattern"
        )
    number = name_match.group(1)

    sb = STATUS_BLOCK_RE.search(text)
    if not sb:
        raise AdrParseError(f"{path.name}: missing `## 狀態` section")
    status_block = sb.group(1).strip()
    if not status_block:
        raise AdrParseError(f"{path.name}: `## 狀態` section is empty")

    sl = STATUS_LINE_RE.search(status_block)
    if not sl:
        raise AdrParseError(
            f"{path.name}: no `**Status**` pattern found in `## 狀態` section"
        )
    status_name = sl.group("name").strip()

    order = [f"{path.name}: {p}" for p in topics_lib.section_problems(text, "zh")]
    en_title, en_filename, en_status_name, en_block = "", "", "", ""
    en_path = path.with_name(path.name[: -len(".md")] + ".en.md")
    if en_path.is_file():
        en_text = en_path.read_text(encoding="utf-8")
        en_fm = FRONTMATTER_RE.match(en_text)
        en_meta = (strict_safe_load(en_fm.group(1)) or {}) if en_fm else {}
        en_title = TITLE_PREFIX_RE.sub("", (en_meta.get("title") or "").strip()).strip()
        en_filename = en_path.name
        order += [f"{en_path.name}: {p}" for p in topics_lib.section_problems(en_text, "en")]
        en_sb = EN_STATUS_BLOCK_RE.search(en_text)
        en_block = en_sb.group(1).strip() if en_sb else ""
        en_sl = STATUS_LINE_RE.search(en_sb.group(1)) if en_sb else None
        en_status_name = en_sl.group("name").strip() if en_sl else ""

    return AdrEntry(
        number=number,
        title=title,
        status_name=status_name,
        rel_path=f"adr/{path.name}",
        en_title=en_title,
        en_filename=en_filename,
        fm_status=str(meta.get("status") or "").strip(),
        en_status_name=en_status_name,
        status_block=status_block,
        en_status_block=en_block,
        order_problems=tuple(order),
    )


def _norm_status(name: str) -> str:
    """`In Progress` / `in-progress` / `Accepted` → the frontmatter spelling."""
    return re.sub(r"[\s_]+", "-", name.strip().lower())


def status_mismatches(entries: List[AdrEntry]) -> List[str]:
    """One line per ADR whose status places disagree (#2664). Empty = consistent."""
    out = []
    for e in entries:
        body = _norm_status(e.status_name)
        zh_file = e.rel_path.split("/", 1)[1]
        if not e.fm_status:
            out.append(
                f"ADR-{e.number}: {zh_file} has no frontmatter `status:` "
                f"(`## 狀態` says {e.status_name!r})"
            )
        elif e.fm_status not in PLANNING_STATUSES:
            out.append(
                f"ADR-{e.number}: {zh_file} frontmatter `status: {e.fm_status}` is not one of "
                f"{sorted(PLANNING_STATUSES)} (the planning index drops the entry)"
            )
        elif e.fm_status != body:
            out.append(
                f"ADR-{e.number}: {zh_file} frontmatter `status: {e.fm_status}` "
                f"!= `## 狀態` {e.status_name!r}"
            )
        if e.en_filename:
            if not e.en_status_name:
                out.append(
                    f"ADR-{e.number}: {e.en_filename} has no `**Status**` line "
                    f"under `## Status` (`## 狀態` says {e.status_name!r})"
                )
            elif _norm_status(e.en_status_name) != body:
                out.append(
                    f"ADR-{e.number}: {e.en_filename} `## Status` {e.en_status_name!r} "
                    f"!= {zh_file} `## 狀態` {e.status_name!r}"
                )
    return out


def convention_problems(entries: List[AdrEntry],
                        topics: "list[topics_lib.Topic] | None") -> List[str]:
    """One line per break of the numbering conventions (`_lib_adr_topics`).

    Every ADR must sit in a topic's range, not above its `issued`, have an
    `.en.md` whose title gives its file name, and in both files a one-line
    status and the sections of `topics_lib.SECTIONS` in their order.
    Every topic's `issued` must reach its highest existing number."""
    out = []
    seen: "dict[str, str]" = {}
    for e in entries:
        if e.number in seen:
            out.append(f"ADR-{e.number}: both {seen[e.number]} and {e.filename} have it — "
                       f"one number, one ADR")
        seen.setdefault(e.number, e.filename)
    for e in entries:
        n = int(e.number)
        where = f"ADR-{e.number} ({e.filename})"
        topic = topics_lib.topic_for(topics or [], n)
        if topic is None:
            out.append(f"{where}: number is in no topic range of {topics_lib.TOPICS_FILE}")
        elif n > topic.issued:
            out.append(f"{where}: number is above topic {topic.id!r}'s `issued: {topic.issued}` "
                       f"— open ADRs with `make adr-new`, which raises it")
        if not e.en_filename:
            out.append(f"{where}: has no `.en.md`; ADRs numbered "
                       f"{topics_lib.FIRST_TOPIC_NUMBER}+ are written in both languages")
        else:
            want = f"{e.number}-{topics_lib.slugify(e.en_title)}.md"
            if e.filename != want:
                out.append(f"{where}: file name must follow the English title: {want} "
                           f"(`make adr-move FROM=ADR-{e.number} TO=ADR-{e.number}` renames it "
                           f"with its references)")
        for label, block in (("`## 狀態`", e.status_block),
                             ("`.en.md` `## Status`", e.en_status_block if e.en_filename else None)):
            if block is None:
                continue
            if "\n" in block or not topics_lib.STATUS_LINE.match(block):
                out.append(f"{where}: {label} must be one line `**Name**（YYYY-MM-DD）` "
                           f"(no emoji; optional `→ ADR-NNN`), got {block[:60]!r}")
        out.extend(f"ADR-{e.number}: {p}" for p in e.order_problems)
    for t in topics or []:
        top = max((int(e.number) for e in entries if t.owns(int(e.number))), default=None)
        if top is not None and t.issued < top:
            out.append(f"{topics_lib.TOPICS_FILE}: topic {t.id!r} `issued: {t.issued}` is below "
                       f"ADR-{top:03d}, which exists — numbers are never reissued")
    return out


def reading_order_problems(entries: List[AdrEntry],
                           sections: "list[topics_lib.Section]") -> List[str]:
    """One line per ADR that `reading:` does not list exactly once."""
    return topics_lib.reading_problems(sections, [e.number for e in entries])


#: Where a git hook says its repository is. With `GIT_DIR` inherited, git takes
#: the working directory for the work tree's root, so a path relative to the ADR
#: directory names another place in the commit.
_GIT_LOCATION_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX")


def _git_read(adr_dir: Path, *args: str) -> "subprocess.CompletedProcess[bytes]":
    """Run git in *adr_dir*, on the repository that directory is in. Only for
    reading a commit: the inherited index is dropped with the rest."""
    env = {k: v for k, v in os.environ.items() if k not in _GIT_LOCATION_ENV}
    return subprocess.run(["git", *args], cwd=adr_dir, env=env,
                          capture_output=True, check=False, timeout=30)


def issued_regressions(topics: "list[topics_lib.Topic]", adr_dir: Path,
                       base: "tuple[str, str] | None" = None,
                       numbers: "Iterable[int]" = ()) -> List[str]:
    """One line per topic whose `issued` is lower than at the base, or that
    the base had and is gone now (a deleted `topics.yaml` included); and one
    per ADR number in *numbers* (the ADRs of this tree) that is reissued.

    A number is reissued when no ADR file had it at the base and it is not
    above the base's `issued` for its topic: an earlier ADR held it and was
    merged or retired since, and a branch that took it independently would
    point the old links and search hits at a different decision. Below 100
    no number is new at all. A number the base already has is left to the
    duplicate check (two branches that each took the next number).

    *base* is `(label, commit)`; by default the repository's diff base
    (`_lint_helpers.resolve_diff_base_ref`: `$LINT_DIFF_BASE`, else
    `origin/$GITHUB_BASE_REF`, else `origin/main`, read at its merge base
    with HEAD, so a base that moved on since the fork is not read as this
    branch lowering it). A base that does not resolve raises
    `DiffBaseMissingError`: it cannot vouch for anything. A base commit
    without `topics.yaml` passes: there is nothing to regress from."""
    if base is None:
        ref, commit = resolve_diff_base_ref()
        base = (f"{ref} ({commit[:9]})", commit)
    label, commit = base
    # `<rev>:./<name>` is read relative to the working directory, the ADR
    # directory itself, so the repository root is never looked up.
    rel = f"./{topics_lib.TOPICS_FILE.name}"
    out = []
    numbers = sorted(set(numbers))
    if numbers:
        listed = _git_read(adr_dir, "ls-tree", "--name-only", commit, "./")
        at_base = {int(m.group(1)) for name in
                   listed.stdout.decode("utf-8", "replace").splitlines()
                   if (m := ADR_FILE_RE.match(name.rsplit("/", 1)[-1].replace(".en.md", ".md")))}
    res = _git_read(adr_dir, "show", f"{commit}:{rel}")
    before: "list[topics_lib.Topic]" = []
    if res.returncode == 0:
        try:
            before = topics_lib.parse_topics(res.stdout.decode("utf-8"), f"{label}:{rel}")
        except (topics_lib.TopicsError, UnicodeDecodeError) as e:
            return [f"cannot read the base copy to compare `issued` against: {e}"]
    if numbers and listed.returncode == 0:
        for n in numbers:
            if n in at_base:
                continue
            if n < topics_lib.FIRST_TOPIC_NUMBER:
                out.append(f"ADR-{n:03d} is new, and numbers below "
                           f"{topics_lib.FIRST_TOPIC_NUMBER} are no longer issued: "
                           f"`make adr-new TOPIC=<id> TITLE=...` takes the next number of a topic")
                continue
            t = topics_lib.topic_for(before, n)
            if t is not None and n <= t.issued:
                out.append(f"ADR-{n} is new here, but {label} had already issued it "
                           f"(topic {t.id!r} issued up to {t.issued}) and no ADR holds it there "
                           f"any more: it was merged or retired, and numbers are never reissued — "
                           f"take a new one with `make adr-new` or `make adr-move`")
    if not before:
        return out
    now = {t.id: t.issued for t in topics}
    for t in before:
        if t.id not in now:
            out.append(f"{topics_lib.TOPICS_FILE}: topic {t.id!r} (issued up to {t.issued} at "
                       f"{label}) is gone — its numbers would be free to reissue")
        elif now[t.id] < t.issued:
            out.append(f"{topics_lib.TOPICS_FILE}: topic {t.id!r} `issued` went from {t.issued} "
                       f"at {label} to {now[t.id]} — numbers are never reissued")
    return out


def discover_adrs(adr_dir: Path = ADR_DIR) -> List[Path]:
    """Return ZH-primary ADR files sorted by number, excluding `.en.md` siblings."""
    files = []
    for p in sorted(adr_dir.iterdir()):
        if not p.is_file() or p.name.endswith(".en.md"):
            continue
        if ADR_FILE_RE.match(p.name):
            files.append(p)
    return files


def _one_table(entries: List[AdrEntry], link_prefix: str, lang: str) -> "list[str]":
    header = "| ADR | Title | Status |" if lang == "en" else "| ADR | 標題 | 狀態 |"
    lines = [header, "|-----|------|------|"]
    for e in entries:
        title, filename = e.title, e.filename
        if lang == "en" and e.en_filename:
            title, filename = e.en_title or e.title, e.en_filename
        title_cell = f"[{title}]({link_prefix}{filename})"
        lines.append(f"| ADR-{e.number} | {title_cell} | {e.status_emoji} {e.status_name} |")
    return lines


def render_table(entries: List[AdrEntry], link_prefix: str = "adr/", lang: str = "zh",
                 topics: "list[topics_lib.Topic] | None" = None) -> str:
    """Render the index: one Markdown table per topic that has ADRs, under a
    bold label (not a heading, so it fits any target's outline). With no
    topics, one unlabelled table of every ADR. An ADR in no topic's range is
    refused by `convention_problems` before anything is rendered.
    Trailing newline included so the sentinel block stays clean.

    `lang="en"` uses the `.en.md` sibling's title and link where one exists and falls
    back to the ZH file otherwise.
    """
    groups: "list[tuple[str, list[AdrEntry]]]" = []
    for t in topics or []:
        mine = [e for e in entries if t.owns(int(e.number))]
        if mine:
            label = (f"{t.en} ({t.lo}–{t.hi})" if lang == "en"
                     else f"{t.zh}（{t.lo}–{t.hi}）")
            groups.append((label, mine))
    if not groups:
        return "\n".join(_one_table(entries, link_prefix, lang)) + "\n"
    blocks = ["\n".join([f"**{label}**", ""] + _one_table(g, link_prefix, lang))
              for label, g in groups]
    return "\n\n".join(blocks) + "\n"


def nav_label(e: AdrEntry, lang: str = "zh") -> str:
    """The nav label: `ADR-NNN <title>`, the English title for `lang="en"`
    (the ZH one when the ADR has no `.en.md`)."""
    title = (e.en_title or e.title) if lang == "en" else e.title
    return f"ADR-{e.number} {title}"


# What YAML 1.2 does not take raw inside a double-quoted scalar, beyond the C0
# controls JSON already escapes: DEL and the C1 controls (NEL among them, which
# YAML would also read as a line break), the line and paragraph separators,
# surrogates, and U+FFFE / U+FFFF.
_YAML_UNPRINTABLE = re.compile("[\x7f-\x9f\u2028\u2029\ud800-\udfff\ufffe\uffff]")


def _yaml_str(text: str) -> str:
    """A double-quoted YAML scalar: a title may hold `: `, `#` or backticks.
    JSON escapes only C0, `"` and `\\`; every other character YAML refuses or
    reads as a line break is escaped as `\\uXXXX`."""
    out = json.dumps(text, ensure_ascii=False)
    return _YAML_UNPRINTABLE.sub(lambda m: f"\\u{ord(m.group()):04x}", out)


def section_label(i: int, s: "topics_lib.Section", lang: str = "zh") -> str:
    """The name of the *i*-th (from 0) reading section, with its place."""
    return f"{i + 1}. {s.en if lang == 'en' else s.zh}"


def render_reading(entries: List[AdrEntry], link_prefix: str, lang: str,
                   sections: "list[topics_lib.Section]") -> str:
    """The reading guide: per section a heading, the sentences that lead into
    it and its ADRs in order. Every listed ADR must be in *entries*
    (`topics_lib.reading_problems` is checked before)."""
    by_number = {e.number: e for e in entries}
    blocks = []
    for i, s in enumerate(sections):
        items = []
        for k, number in enumerate(s.adrs, 1):
            e = by_number[number]
            title, filename = e.title, e.filename
            if lang == "en" and e.en_filename:
                title, filename = e.en_title or e.title, e.en_filename
            items.append(f"{k}. [ADR-{number} {title}]({link_prefix}{filename})")
        blocks.append("\n".join([f"### {section_label(i, s, lang)}", "",
                                 s.intro_en if lang == "en" else s.intro_zh, ""] + items))
    return "\n\n".join(blocks) + "\n"


def render_nav(entries: List[AdrEntry],
               sections: "list[topics_lib.Section] | None" = None) -> "list[str]":
    """mkdocs.yml nav items, without indentation: one group per reading
    section holding its ADRs in order, or one flat item per ADR when there is
    no reading order."""
    def item(e: AdrEntry) -> str:
        return f"- {_yaml_str(nav_label(e))}: {e.rel_path}"

    if not sections:
        return [item(e) for e in entries]
    by_number = {e.number: e for e in entries}
    out = []
    for i, s in enumerate(sections):
        out.append(f"- {_yaml_str(section_label(i, s))}:")
        out += ["  " + item(by_number[n]) for n in s.adrs]
    return out


def render_nav_en(entries: List[AdrEntry],
                  sections: "list[topics_lib.Section] | None" = None) -> "list[str]":
    """`nav_translations` lines for the English site: one per reading section
    and one per ADR whose English label differs. An ADR with no `.en.md` keeps
    its ZH label there, as its page does (`--check` refuses such an ADR)."""
    pairs = [(section_label(i, s), section_label(i, s, "en"))
             for i, s in enumerate(sections or [])]
    pairs += [(nav_label(e), nav_label(e, "en")) for e in entries]
    return [f"{_yaml_str(zh)}: {_yaml_str(en)}" for zh, en in pairs if en != zh]


def replace_yaml_block(content: str, block: "tuple[str, str]", body: "list[str]",
                       target: Path = MKDOCS_YML) -> str:
    """Replace the lines between the `# <START>` and `# <END>` comment lines,
    indenting each line of *body* like the START comment."""
    start, end = block
    lines = content.split("\n")
    starts = [i for i, ln in enumerate(lines) if ln.lstrip().startswith(f"# {start}")]
    ends = [i for i, ln in enumerate(lines) if ln.lstrip() == f"# {end}"]
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        raise ValueError(
            f"{_display(target)} must hold exactly one `# {start}` line followed by one "
            f"`# {end}` line (found {len(starts)} and {len(ends)})")
    i, j = starts[0], ends[0]
    indent = lines[i][: len(lines[i]) - len(lines[i].lstrip())]
    if lines[j][: len(lines[j]) - len(lines[j].lstrip())] != indent:
        raise ValueError(f"{_display(target)}: `# {end}` is not indented like `# {start}`")
    return "\n".join(lines[: i + 1] + [indent + b for b in body] + lines[j:])


def render_mkdocs(content: str, entries: List[AdrEntry], target: Path = MKDOCS_YML,
                  sections: "list[topics_lib.Section] | None" = None) -> str:
    """mkdocs.yml with both ADR nav blocks rendered."""
    content = replace_yaml_block(content, NAV_BLOCK, render_nav(entries, sections), target)
    return replace_yaml_block(content, NAV_EN_BLOCK, render_nav_en(entries, sections), target)


def replace_sentinel_block(content: str, table: str, target: Path = TARGET_DOC,
                           markers: "tuple[str, str]" = (SENTINEL_START, SENTINEL_END)) -> str:
    """Replace whatever sits between the two *markers* (the index table's by
    default) with the rendered text."""
    start, end = markers
    pattern = re.compile(
        r"(" + re.escape(start) + r"\n)"
        r"(?:.*?\n)?"  # optional: the two sentinels may sit on adjacent lines
        r"(" + re.escape(end) + r")",
        re.DOTALL,
    )
    if not pattern.search(content):
        raise ValueError(
            f"Sentinel block missing in target doc. Add the following two lines around an empty "
            f"region in {_display(target)}:\n"
            f"  {start}\n  {end}"
        )
    return pattern.sub(lambda m: m.group(1) + table + "\n" + m.group(2), content, count=1)


def render_target(current: str, entries: List[AdrEntry], target: Path, prefix: str, lang: str,
                  topics: "list[topics_lib.Topic] | None",
                  sections: "list[topics_lib.Section] | None") -> str:
    """*current* (the text of *target*) with every generated block rendered.
    The reading guide goes where its markers are; the two READMEs must have
    them, so dropping the block there is an error and not a silent loss."""
    if lang == "mkdocs":
        return render_mkdocs(current, entries, target, sections)
    new = replace_sentinel_block(current, render_table(entries, prefix, lang, topics), target)
    if target.resolve().parent == ADR_DIR or READING_START in current:
        new = replace_sentinel_block(new, render_reading(entries, prefix, lang, sections or []),
                                     target, (READING_START, READING_END))
    return new


def _display(path: Path) -> str:
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        # `--target` lives outside REPO_ROOT (e.g., test fixtures under /tmp);
        # fall back to the absolute path so the message stays readable.
        return str(path)


def read_target_doc(target: Path, flag: "str | None") -> "str | None":
    """The text of the doc whose sentinel block is rewritten, or ``None``
    after one ERROR line when it cannot be read (#3980): the block lives in
    an existing doc, so a doc that is not there is the caller's mistake,
    named as such, not a traceback."""
    whose = f"the value given to {flag}" if flag else "the default target doc"
    try:
        return target.read_text(encoding="utf-8")
    except FileNotFoundError:
        print(f"ERROR: {_display(target)} does not exist; the ADR index is written between "
              f"the sentinel lines of an existing doc — check {whose}", file=sys.stderr)
    except (OSError, UnicodeDecodeError) as exc:
        detail = getattr(exc, "strerror", None) or str(exc)
        print(f"ERROR: cannot read {_display(target)}: {detail} — check {whose}",
              file=sys.stderr)
    return None


@exit_on_output_write_error
def main() -> int:
    ap = ToolArgumentParser(
        description="Generate the ADR index tables (architecture-and-design.md + docs/adr/README{,.en}.md).",
    )
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="exit 1 if rendered table differs (drift gate)")
    mode.add_argument("--write", action="store_true", help="apply rendered table to target doc")
    ap.add_argument(
        "--adr-dir",
        type=Path,
        default=ADR_DIR,
        help="ADR directory (default: docs/adr/)",
    )
    ap.add_argument(
        "--target",
        type=Path,
        default=None,
        help="Render a single ZH target doc instead of the default three",
    )
    args = ap.parse_args()

    adr_files = discover_adrs(args.adr_dir)
    if not adr_files:
        print(f"ERROR: no ADRs found under {args.adr_dir}", file=sys.stderr)
        return 2

    try:
        entries = [parse_adr(p) for p in adr_files]
    except AdrParseError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    topics_path = args.adr_dir / topics_lib.TOPICS_FILE.name
    try:
        topics_text = topics_path.read_text(encoding="utf-8") if topics_path.is_file() else None
        topics = topics_lib.parse_topics(topics_text) if topics_text is not None else None
        sections = topics_lib.parse_reading(topics_text) if topics_text is not None else []
    except (topics_lib.TopicsError, OSError, UnicodeDecodeError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    problems = convention_problems(entries, topics)
    # The default targets are ordered by it; a single `--target` (the table)
    # is not, and may come with a `topics.yaml` that keeps none.
    if sections or not args.target:
        problems += reading_order_problems(entries, sections)
    # The base comparison is the gate's job only: it needs git and a base
    # ref, which a `--write` (as run by `make adr-new`, or in a clone with no
    # origin/main) has no reason to need. CI and pre-commit run `--check`.
    if args.check:
        try:
            problems += issued_regressions(topics or [], args.adr_dir, None,
                                           [int(e.number) for e in entries])
        except DiffBaseMissingError as e:
            print(f"ERROR: cannot compare docs/adr/topics.yaml `issued` with the base: {e}",
                  file=sys.stderr)
            return 2
    if problems:
        for line in problems:
            print(f"CONVENTION: {line}", file=sys.stderr)
        print("  Numbering, status, section-order and reading-order rules: docs/adr/topics.yaml and "
              "scripts/tools/_lib_adr_topics.py; nothing was written.", file=sys.stderr)
        return 1

    mismatches = status_mismatches(entries)
    if mismatches:
        for line in mismatches:
            print(f"STATUS MISMATCH: {line}", file=sys.stderr)
        print(
            "  An ADR's status is written in up to three places: frontmatter `status:`, "
            "the `## 狀態` line, and the `.en.md` `## Status` line. Change all of them "
            "together; nothing was written.",
            file=sys.stderr,
        )
        return 1

    targets = [(args.target, "adr/", "zh")] if args.target else list(DEFAULT_TARGETS)
    stale, changed, pending = [], [], []
    # #2128: --target is named only when the operator gave it.
    flag = "--target" if args.target else None
    for target, prefix, lang in targets:
        # #3980: the doc is read before it is rewritten, so its preconditions
        # are checked before the read too (a directory or FIFO would otherwise
        # end as a traceback or block), and a doc that is not there is said so.
        check_repo_artifact(target, flag=flag)
        current = read_target_doc(target, flag)
        if current is None:
            return 2
        try:
            new = render_target(current, entries, target, prefix, lang, topics, sections)
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        if new != current:
            stale.append(_display(target))
            pending.append((target, new))

    if args.write and pending:
        # #4250: every doc is read, rendered and judged before the first is
        # written — a sentinel missing from a later doc, or a read-only one,
        # no longer leaves the earlier ones rewritten. #2128: rc 2 + one line
        # naming the doc.
        with output_write(pending[0][0], flag=flag):
            write_repo_artifacts(pending, flag=flag)
        changed.extend(_display(target) for target, _new in pending)

    if args.check:
        if not stale:
            print(f"OK: ADR index up-to-date in {len(targets)} target(s) ({len(entries)} entries)")
            return 0
        for name in stale:
            print(f"DRIFT: ADR index in {name} is stale.", file=sys.stderr)
        print(
            "  Run `make adr-index` (or `python scripts/tools/dx/generate_adr_index.py --write`) to sync.",
            file=sys.stderr,
        )
        return 1

    # --write
    if not changed:
        print(f"OK: no change ({len(entries)} entries)")
    for name in changed:
        print(f"WROTE: {name} ({len(entries)} entries)")
    return 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
