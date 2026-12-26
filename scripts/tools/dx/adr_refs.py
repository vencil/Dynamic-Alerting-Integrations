#!/usr/bin/env python3
"""adr_refs.py — open a new ADR, move every reference of an ADR, or rename one of its sections.

An ADR is merged into another, retired into another, or renumbered; one of
its sections is renamed or renumbered. Each of these leaves references all
over the repository — code comments, docs, generated copies, ``adr-check``
markers, links with anchors — pointing at what is no longer there. This tool
rewrites them in one pass, with the same parser as
``lint/check_adr_section_refs.py`` (``scripts/tools/_lib_adr_refs.py``), so
what the lint calls a reference is what gets moved.

Subcommands:

``new TOPIC "English title" [--title-zh "<Chinese title>"]``
    Issues the next number of TOPIC (``docs/adr/topics.yaml``: its
    ``issued`` + 1, which is written back, and the number is added to the
    reading order there), and writes the Chinese and
    English skeletons ``<number>-<slug>.md`` / ``.en.md``, the slug derived
    from the English title, status ``Proposed`` dated today. Refused (exit 2)
    for an unknown topic, a full range, an empty slug or a number that
    already has a file. ``make adr-new`` then regenerates the ADR index, the
    planning index and the doc map, which list the new files.

``move ADR-a ADR-b [--section-map OLD=NEW ...]``
    Every reference of ADR-a becomes one of ADR-b: ``ADR-a``, ``ADR-a §X``
    (and the sections chained after it, or on the next line), the markers
    of ``gen_adr_checks.py`` (``ADR-a/9.3b``), and the files ``a-<slug>.md`` / ``a-<slug>.en.md``
    by any relative path. ``--section-map`` renames sections on the way
    (``'Background=Context'``, ``'9=3'``); a section not in the map keeps its token.

    * ADR-b has no file yet — a renumbering: ADR-a's files are renamed to
      ``b-<slug>`` (``git mv``) and their own title follows. From 100 up the
      slug is derived from the English title (``_lib_adr_topics.slugify``);
      below 100 the old one is kept.
    * ADR-b is ADR-a — a rename: the files take the slug of their current
      English title, with every reference to them (after the English title
      of an ADR changed).
    * ADR-b exists — a merge or a retirement: ADR-a leaves the reading order
      of ``topics.yaml`` and its files are removed
      (``git rm``; merge their content into ADR-b and commit first: ADR-a
      with uncommitted changes is refused, exit 2). Every rewritten
      ``ADR-b §X`` — a ``--section-map`` target included — must name a
      section of ADR-b, and every anchor of a link
      into ADR-a's files a heading of ADR-b's file in that language; when one
      does not, nothing is written and they are listed (exit 1): add a
      ``--section-map`` entry, or fix the reference first.

``rename-section ADR-n OLD NEW``
    OLD and NEW are section tokens as a reference writes them: a number
    (``9``), a code (``D3``) or a heading name (``Consequences``). The
    heading of ADR-n that OLD names (in each language file where one does)
    is renamed, then every ``ADR-n §OLD`` reference, ``adr-check`` marker
    (number only), generated ``adr-checks section=`` block and link anchor
    to that heading. When a reference to ADR-n no longer names a section
    afterwards, nothing is written and it is listed (exit 1).

Scope: ``git ls-files`` text files (symlinks skipped). ``CHANGELOG.md`` only
in its ``## [Unreleased]`` section: released notes record what a release
said at the time.

Derived files: a copy a generator writes verbatim is rewritten with its
source, but some generators reflow text (``swag`` wraps the descriptions in
``swagger.yaml``) or index the ADRs. After a write the tool prints the
regenerate commands for what it touched (``DERIVED``), then the checks to run.

Usage:
    python3 scripts/tools/dx/adr_refs.py new tenant-api "Caller identity" --title-zh "<Chinese title>"
    python3 scripts/tools/dx/adr_refs.py move ADR-a ADR-b --dry-run
    python3 scripts/tools/dx/adr_refs.py move ADR-a ADR-b --section-map 'Background=Consequences'
    python3 scripts/tools/dx/adr_refs.py rename-section ADR-201 9 10
    make adr-new TOPIC=tenant-api TITLE="Caller identity" [TITLE_ZH="<Chinese title>"] [DRY_RUN=1]
    make adr-move FROM=ADR-a TO=ADR-b [SECTION_MAP='A=B C=D'] [DRY_RUN=1]
    make adr-rename-section ADR=ADR-201 OLD=9 NEW=10 [DRY_RUN=1]

Exit: 0 written (or, with --dry-run, listed) | 1 references the rewrite
would leave unresolved; nothing written | 2 caller error (bad ADR, bad map,
not a git checkout, a git command failed).
"""
from __future__ import annotations

import argparse
import datetime
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))
sys.path.insert(0, os.path.join(_THIS_DIR, "..", "lint"))
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, CallerError  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_output import check_writable_artifact, write_repo_artifacts  # noqa: E402
from _lib_adr_refs import (  # noqa: E402
    ADR_DIR,
    ADR_FILE,
    heading_lines,
    load_adrs,
    parse_heading,
    section_exists,
    section_spans,
)
from check_doc_links import _gfm_anchor  # noqa: E402  (the site's and GitHub's anchor)
import _lib_adr_topics as topics_lib  # noqa: E402  (#5054: topic ranges, issued, slug)
from _lib_versions import PlatformVersionUnreadable, require_platform_version  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
GIT_TIMEOUT = 60

SKIP_PATHS = {
    "docs/CHANGELOG.md": "a symlink to CHANGELOG.md",
    "tests/dx/test_adr_refs.py": "this tool's fixtures: a made-up repository's ADRs",
    "tests/dx/test_adr_topics.py": "fixtures of the numbering conventions: made-up ADRs",
    "tests/lint/test_check_adr_section_refs.py": "the lint's fixtures: made-up ADRs and references",
    "tests/dx/test_generate_adr_index.py": "the index generator's fixtures: made-up ADR entries",
    "tests/shared/test_dry_run_no_write.py": "the dry-run harness's fixture: a made-up repository's ADRs",
}
SKIP_SUFFIXES = (".golden", ".png", ".jpg", ".svg", ".ico", ".gz", ".woff", ".woff2", ".pdf")
_UNRELEASED = re.compile(r"^## \[Unreleased\][^\n]*\n", re.M)
_NEXT_RELEASE = re.compile(r"^## \[", re.M)

# Generated files and the command that regenerates them: (path pattern of a
# touched file, command). Printed after a write when a touched file matches.
DERIVED: tuple[tuple[str, str], ...] = (
    (r"^docs/adr/|^mkdocs\.yml$", "make adr-index"),
    (r"^docs/adr/", "python3 scripts/tools/dx/generate_doc_map.py --generate --lang all"),
    (r"^docs/adr/|adr-check", "python3 scripts/tools/dx/gen_adr_checks.py --write"),
    (r"^components/tenant-api/.*\.go$|^components/tenant-api/docs/swagger\.", "make api-docs"),
    (r"^components/threshold-exporter/app/pkg/config/recipe_contract\.json$"
     r"|^scripts/tools/dx/gen_recipe_contract\.py$|^rule-packs/recipes/", "make recipe-contract"),
    (r"^rule-packs/", "make rulepack-configmaps"),
    (r"^\.agents/", "make agent-adapters"),
    (r"^tools/portal/src/", "make eslint-suppressions"),
    (r"^scripts/tools/.*\.py$", "python3 scripts/tools/dx/generate_tool_map.py --generate --lang all"),
)


@dataclass
class Plan:
    """What a run would do: new text per file, renames, removals."""
    texts: dict[str, str] = field(default_factory=dict)  # rel → new text
    counts: dict[str, int] = field(default_factory=dict)  # rel → replacements
    renames: list[tuple[str, str]] = field(default_factory=list)
    removals: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # printed after what was written


def _git(root: Path, *args: str) -> str:
    try:
        res = subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=GIT_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        raise CallerError(f"git {args[0]}: {e}") from e
    if res.returncode != 0:
        raise CallerError(f"git {' '.join(args)}: {res.stderr.decode('utf-8', 'replace').strip()}")
    try:
        return res.stdout.decode("utf-8")
    except UnicodeDecodeError as e:
        # Not "replace": a path with U+FFFD in it names no file, and the
        # rewrite would then miss it or fail half way. Refuse before writing.
        raise CallerError(f"git {args[0]}: output is not UTF-8 (a file name in another encoding?): {e}") from e


def tracked_text(root: Path) -> dict[str, str]:
    """rel → text of every tracked text file in scope."""
    out: dict[str, str] = {}
    for rel in _git(root, "ls-files", "-z").split("\0"):
        if not rel or rel in SKIP_PATHS or rel.endswith(SKIP_SUFFIXES):
            continue
        p = root / rel
        if p.is_symlink() or not p.is_file():
            continue
        try:
            with open(p, encoding="utf-8", newline="") as f:
                out[rel] = f.read()
        except (OSError, UnicodeDecodeError):
            continue
    return out


def adr_files(root: Path, num: str) -> dict[str, str]:
    """'' / '.en' → the file name of ADR num in that language."""
    out = {}
    for p in sorted((root / ADR_DIR).glob(f"{num}-*.md")):
        m = ADR_FILE.match(p.name)
        if m:
            out[m.group(3) or ""] = p.name
    return out


def _slug_name(root: Path, num: str, files: dict[str, str]) -> "dict[str, str]":
    """ADR-num's file names under its current English title's slug, by
    language; {} when it has no `.en.md` or its title gives no slug."""
    en = files.get(".en")
    if not en:
        return {}
    slug = topics_lib.slugify(topics_lib.adr_title(
        (root / ADR_DIR / en).read_text(encoding="utf-8")))
    if not slug:
        return {}
    return {lang: f"{num}-{slug}{lang}.md" for lang in files}


def _number(arg: str) -> str:
    m = re.fullmatch(r"(?:ADR-)?(\d{3})", arg.strip())
    if not m:
        raise CallerError(f"not an ADR number: {arg!r} (write ADR-NNN)")
    return m.group(1)


def _editable(rel: str, text: str) -> tuple[str, str, str]:
    """(before, editable, after): CHANGELOG.md is edited only in its
    Unreleased section."""
    if rel != "CHANGELOG.md":
        return "", text, ""
    m = _UNRELEASED.search(text)
    if not m:
        return text, "", ""
    n = _NEXT_RELEASE.search(text, m.end())
    end = n.start() if n else len(text)
    return text[:m.end()], text[m.end():end], text[end:]


def _replace_sections(text: str, adr: str, mapping: dict[str, str]) -> tuple[str, int, list[tuple[str, str]]]:
    """text with every section token of an ADR-adr reference that mapping
    names replaced; the count, and the (token, line) of those it does not."""
    lines = text.split("\n")
    spans = section_spans(lines)
    by_line: dict[int, list] = {}
    kept: list[tuple[str, str]] = []
    n = 0
    for s in spans:
        if s.adr != adr:
            continue
        new = mapping.get(s.token.rstrip(".").lower())
        if new is None:
            kept.append((s.token, lines[s.line].strip()))
            continue
        by_line.setdefault(s.line, []).append((s.start, s.end, new))
    for i, edits in by_line.items():
        line = lines[i]
        for start, end, new in sorted(edits, reverse=True):
            line = line[:start] + new + line[end:]
            n += 1
        lines[i] = line
    return "\n".join(lines), n, kept


def _anchors(root: Path, name: str) -> set[str]:
    lines = (root / ADR_DIR / name).read_text(encoding="utf-8").splitlines()
    return {_gfm_anchor(text) for _, _, text in heading_lines(lines)}


def plan_move(root: Path, a: str, b: str, section_map: dict[str, str]) -> Plan:
    files_a, files_b = adr_files(root, a), adr_files(root, b)
    if not files_a:
        raise CallerError(f"ADR-{a} has no file under {ADR_DIR}/")
    derived = _slug_name(root, b, files_a) if int(b) >= topics_lib.FIRST_TOPIC_NUMBER else {}
    if a == b:
        if not derived or all(derived[lang] == name for lang, name in files_a.items()):
            raise CallerError(f"ADR-{a}'s file names already follow its English title "
                              f"(or it has none); FROM and TO are the same ADR")
        files_b = {}
    # A file git does not track is neither read for references nor moved by
    # `git mv`: refuse before anything is planned (a fresh `make adr-new`
    # skeleton is the usual one).
    rels = [(ADR_DIR / name).as_posix() for name in files_a.values()]
    untracked = [r for r in rels if not _git(root, "ls-files", "--", r).strip()]
    if untracked:
        raise CallerError(f"git does not track {', '.join(untracked)}; "
                          f"`git add` it first, so it is moved and its references rewritten")
    merge = bool(files_b)
    plan = Plan()
    # File names: ADR-a's become ADR-b's: the English title's slug from 100
    # up, the old slug below.
    name_map: dict[str, str] = {}
    for lang, name in files_a.items():
        if merge:
            target = files_b.get(lang) or files_b.get("") or next(iter(files_b.values()))
        else:
            target = derived.get(lang) or f"{b}{name[3:]}"
        name_map[name] = target
        if merge:
            plan.removals.append((ADR_DIR / name).as_posix())
        else:
            plan.renames.append(((ADR_DIR / name).as_posix(), (ADR_DIR / target).as_posix()))
    mapping = {k.lower(): v for k, v in section_map.items()}
    id_re = re.compile(rf"(?<![\w-])ADR-{a}(?!\d)")
    path_re = re.compile(r"(?<![\w.-])(" + "|".join(re.escape(n) for n in sorted(name_map, key=len, reverse=True)) + r")(#[^\s)\"'>\]]*)?")
    headings_b = load_adrs(root).get(b, []) if merge else []
    anchors_b = {lang: _anchors(root, n) for lang, n in files_b.items()} if merge else {}
    if merge:
        # A mapped token is written as given: it must name a section of ADR-b
        # as much as a kept one does.
        for src, dst in sorted(mapping.items()):
            if not section_exists(headings_b, dst):
                plan.unresolved.append(f"--section-map {src}={dst}: ADR-{b} has no section {dst}")
        # git rm drops the file and its working-tree edits with it: refuse
        # while ADR-a has changes not yet committed (the merged text may
        # still be there).
        dirty = _git(root, "status", "--porcelain", "--", *plan.removals).strip()
        if dirty:
            raise CallerError(f"ADR-{a} has uncommitted changes; commit or discard them first:\n{dirty}")
    texts = tracked_text(root)
    removed = set(plan.removals)
    for rel, text in texts.items():
        if rel in removed:
            continue
        before, body, after = _editable(rel, text)
        n_drop = 0
        if merge and rel == topics_lib.TOPICS_FILE.as_posix():
            # ADR-b has its own place in the reading order: ADR-a's line goes
            # instead of becoming a second one of ADR-b.
            try:
                kept_body = topics_lib.drop_reading(body, a)
            except topics_lib.TopicsError as e:
                raise CallerError(f"without ADR-{a}: {e}") from e
            n_drop, body = int(kept_body != body), kept_body
        if not n_drop and f"ADR-{a}" not in body and not any(n in body for n in name_map):
            continue
        body, n_sec, kept = _replace_sections(body, a, mapping)
        if merge:
            for tok, line in kept:
                if not section_exists(headings_b, tok):
                    plan.unresolved.append(f"{rel}: ADR-{a} §{tok} — ADR-{b} has no such section: {line[:120]}")

        def _path(m: re.Match[str]) -> str:
            target = name_map[m.group(1)]
            anchor = m.group(2) or ""
            if merge and anchor:
                lang = ".en" if target.endswith(".en.md") else ""
                if anchor[1:] not in anchors_b.get(lang, set()):
                    plan.unresolved.append(f"{rel}: link {m.group(0)} — {target} has no heading {anchor}")
            return target + anchor

        body, n_path = path_re.subn(_path, body)
        body, n_id = id_re.subn(f"ADR-{b}", body)
        n = n_drop + n_sec + n_path + n_id
        if n:
            plan.texts[rel] = before + body + after
            plan.counts[rel] = n
    if not merge:
        # The renamed files carry their own title "# ADR-a:"; rewritten above
        # under their old name, written under the new one.
        for old, new in plan.renames:
            if old in plan.texts:
                plan.texts[new] = plan.texts.pop(old)
                plan.counts[new] = plan.counts.pop(old)
    if not merge and int(b) >= topics_lib.FIRST_TOPIC_NUMBER:
        # Moving into a topic issues the number: the topic's `issued` rises
        # to it, so `make adr-new` never hands it out again.
        try:
            topics = topics_lib.load_topics(root)
        except topics_lib.TopicsError as e:
            raise CallerError(str(e)) from e
        topic = topics_lib.topic_for(topics, int(b))
        if topic is None:
            raise CallerError(f"ADR-{b} is in no topic range of {topics_lib.TOPICS_FILE}")
        if int(b) > topic.issued:
            rel = topics_lib.TOPICS_FILE.as_posix()
            current = plan.texts.get(rel) or (root / rel).read_text(encoding="utf-8")
            plan.texts[rel] = topics_lib.set_issued(current, topic.id, int(b))
            plan.counts.setdefault(rel, 0)
    return plan


def _match_heading(raw: str, old: str) -> bool:
    h = parse_heading(raw)
    o = old.rstrip(".").lower()
    if re.fullmatch(r"\d+(?:\.\d+)*", o):
        return h.number == o
    if h.code and h.code == o:
        return True
    return bool(h.name) and re.sub(r"\s+", "", h.name) == re.sub(r"\s+", "", o)


def _rename_heading(raw: str, old: str, new: str) -> str:
    """The heading text raw with the part old names replaced by new."""
    o = old.rstrip(".")
    m = re.match(r"^(\W*?)" + re.escape(o) + r"(?=[.)、：:\s]|$)", raw)
    if m:
        return raw[:m.end(1)] + new + raw[m.end():]
    i = raw.lower().find(o.lower())
    if i < 0:
        raise CallerError(f"cannot find {old!r} in the heading {raw!r}")
    return raw[:i] + new + raw[i + len(o):]


def plan_rename_section(root: Path, n: str, old: str, new: str) -> Plan:
    files = adr_files(root, n)
    if not files:
        raise CallerError(f"ADR-{n} has no file under {ADR_DIR}/")
    if not old.strip() or not new.strip():
        raise CallerError("OLD and NEW must not be empty")
    plan = Plan()
    texts = tracked_text(root)
    anchor_map: dict[str, tuple[str, str]] = {}  # file name → (old anchor, new anchor)
    adr_texts: dict[str, str] = {}
    for name in files.values():
        rel = (ADR_DIR / name).as_posix()
        lines = texts[rel].split("\n")
        hits = [(i, text) for i, _, text in heading_lines(lines) if _match_heading(text, old)]
        if len(hits) > 1:
            raise CallerError(f"{rel}: {len(hits)} headings match {old!r}; name one by a longer name")
        clash = [t for _, _, t in heading_lines(lines) if _match_heading(t, new)]
        if clash:
            raise CallerError(f"{rel}: the heading {clash[0]!r} is already named {new!r}")
        if not hits:
            continue
        i, text = hits[0]
        renamed = _rename_heading(text, old, new)
        lines[i] = lines[i].replace(text, renamed, 1)
        anchor_map[name] = (_gfm_anchor(text), _gfm_anchor(renamed))
        if re.fullmatch(r"\d+", old.strip()):
            block = re.compile(r"(<!-- BEGIN GENERATED: adr-checks section=)" + re.escape(old.strip()) + r"(?= -->)")
            lines = [block.sub(r"\g<1>" + new.strip(), ln) for ln in lines]
        adr_texts[rel] = "\n".join(lines)
    if not anchor_map:
        raise CallerError(f"no heading of ADR-{n} is named {old!r}")
    mapping = {old.rstrip(".").lower(): new}
    link_re = {
        name: re.compile(r"(?<![\w.-])" + re.escape(name) + r"#" + re.escape(a_old) + r"(?![\w-])")
        for name, (a_old, _) in anchor_map.items()
    }
    self_re = {name: re.compile(r"\]\(#" + re.escape(a_old) + r"\)") for name, (a_old, _) in anchor_map.items()}
    for rel, text in texts.items():
        before, body, after = _editable(rel, adr_texts.get(rel, text))
        count = 1 if rel in adr_texts else 0
        body, n_sec, _ = _replace_sections(body, n, mapping)
        count += n_sec
        for name, (_, a_new) in anchor_map.items():
            body, k = link_re[name].subn(f"{name}#{a_new}", body)
            count += k
            if rel == (ADR_DIR / name).as_posix():
                body, k = self_re[name].subn(f"](#{a_new})", body)
                count += k
        if count:
            plan.texts[rel] = before + body + after
            plan.counts[rel] = count
    # Every reference to ADR-n must still name a section once renamed.
    headings = []
    for name in files.values():
        rel = (ADR_DIR / name).as_posix()
        lines = plan.texts.get(rel, texts[rel]).split("\n")
        headings += [parse_heading(t) for _, _, t in heading_lines(lines)]
    for rel, text in texts.items():
        text = plan.texts.get(rel, text)
        if f"ADR-{n}" not in text:
            continue
        for s in section_spans(text.split("\n")):
            if s.adr == n and not section_exists(headings, s.token):
                plan.unresolved.append(f"{rel}: ADR-{n} §{s.token} names no section after the rename")
    return plan


def apply(root: Path, plan: Plan) -> None:
    # Every file to rewrite is judged writable before the first git mv / rm
    # and the first write (#4250): a refused one leaves the tree untouched.
    # A renamed file is judged under its old name, where it still is.
    before = {new: old for old, new in plan.renames}
    for rel in plan.texts:
        check_writable_artifact(root / before.get(rel, rel))
    for old, new in plan.renames:
        _git(root, "mv", "--", old, new)
    for rel in plan.removals:
        _git(root, "rm", "-q", "--", rel)  # committed (plan_move refuses otherwise); merged into ADR-b
    # Bytes: written exactly as read, line endings included.
    write_repo_artifacts([(root / rel, text.encode("utf-8")) for rel, text in plan.texts.items()])


def derived(touched: list[str]) -> list[str]:
    """The regenerate commands for the touched files, in DERIVED order."""
    out = []
    for pattern, cmd in DERIVED:
        rx = re.compile(pattern)
        if any(rx.search(rel) for rel in touched) and cmd not in out:
            out.append(cmd)
    return out


def report(plan: Plan, dry_run: bool) -> int:
    verb = "would change" if dry_run else "changed"
    for old, new in plan.renames:
        print(f"{'would rename' if dry_run else 'renamed'} {old} → {new}", file=sys.stderr)
    for rel in plan.removals:
        print(f"{'would remove' if dry_run else 'removed'} {rel}", file=sys.stderr)
    for rel in sorted(plan.counts):
        print(f"  {rel}: {plan.counts[rel]}", file=sys.stderr)
    total = sum(plan.counts.values())
    print(f"{verb} {total} reference(s) in {len(plan.counts)} file(s)", file=sys.stderr)
    if plan.unresolved:
        print(f"❌ {len(plan.unresolved)} reference(s) would name nothing; nothing written:", file=sys.stderr)
        for u in plan.unresolved:
            print(f"  {u}", file=sys.stderr)
        return EXIT_VIOLATION
    touched = sorted(set(plan.counts) | {n for _, n in plan.renames} | set(plan.removals))
    cmds = derived(touched)
    if cmds:
        print("Regenerate:" if not dry_run else "Would then regenerate:", file=sys.stderr)
        for c in cmds:
            print(f"  {c}", file=sys.stderr)
    print("Then check: python3 scripts/tools/lint/check_adr_section_refs.py --ci; "
          "pre-commit run --files <the files above>", file=sys.stderr)
    return EXIT_OK


# The skeletons `new` writes; the sections after the status are those of
# `topics_lib.SECTIONS`. One line of status, no emoji: the index derives the emoji.
_SKELETON = {
    "zh": """---
title: "ADR-{n}: {title_zh}"
tags: [adr]
audience: [platform-engineers]
version: {version}
lang: zh
id: ADR-{n}
tracking_kind: adr
status: proposed
created_at: {date}
updated_at: {date}
---

# ADR-{n}: {title_zh}

> **Language / 語言：** **中文 (Current)** | [English](./{n}-{slug}.en.md)

## 狀態

**Proposed**（{date}）
{sections}""",
    "en": """---
title: "ADR-{n}: {title}"
tags: [adr]
audience: [platform-engineers]
version: {version}
lang: en
---

# ADR-{n}: {title}

> **Language / 語言：** [中文](./{n}-{slug}.md) | **English (Current)**

## Status

**Proposed** ({date})
{sections}""",
}


def _yaml_title(text: str) -> str:
    """*text* as it may stand inside the skeleton's double-quoted `title:`."""
    if any(c in text for c in '"\\\n'):
        raise CallerError(f"a title may not hold a double quote, a backslash or a line break: {text!r}")
    return text.strip()


def plan_new(root: Path, topic_id: str, title: str, title_zh: str,
             today: "datetime.date | None" = None) -> Plan:
    """The files `new` writes: the two skeletons and topics.yaml."""
    try:
        topics = topics_lib.load_topics(root)
    except topics_lib.TopicsError as e:
        raise CallerError(str(e)) from e
    topic = next((t for t in topics if t.id == topic_id), None)
    if topic is None:
        raise CallerError(f"no topic {topic_id!r}; topics: {', '.join(t.id for t in topics)}")
    n = topic.issued + 1
    if n > topic.hi:
        raise CallerError(f"topic {topic_id!r} has issued every number up to {topic.hi}; "
                          f"widen its range in {topics_lib.TOPICS_FILE}")
    title, title_zh = _yaml_title(title), _yaml_title(title_zh or title)
    slug = topics_lib.slugify(title)
    if not slug:
        raise CallerError(f"the English title {title!r} gives an empty file name; "
                          f"write it with ASCII letters or digits")
    taken = sorted(p.name for p in (root / ADR_DIR).glob(f"{n}-*.md"))
    if taken:
        raise CallerError(f"ADR-{n} already has {', '.join(taken)}; "
                          f"{topics_lib.TOPICS_FILE} `issued` of {topic_id!r} is behind")
    try:
        version = require_platform_version(root / "mkdocs.yml")
    except PlatformVersionUnreadable as e:
        raise CallerError(str(e)) from e
    sections = {lang: "".join(f"\n## {name}\n" for name in names[1:])
                for lang, names in topics_lib.SECTIONS.items()}
    fields = dict(n=n, slug=slug, title=title, title_zh=title_zh, version=version,
                  date=(today or datetime.date.today()).isoformat())
    topics_rel = topics_lib.TOPICS_FILE.as_posix()
    plan = Plan()
    plan.texts[(ADR_DIR / f"{n}-{slug}.md").as_posix()] = _SKELETON["zh"].format(
        sections=sections["zh"], **fields)
    plan.texts[(ADR_DIR / f"{n}-{slug}.en.md").as_posix()] = _SKELETON["en"].format(
        sections=sections["en"], **fields)
    text = topics_lib.set_issued(
        (root / topics_lib.TOPICS_FILE).read_text(encoding="utf-8"), topic_id, n)
    try:
        plan.texts[topics_rel], after = topics_lib.insert_reading(text, topic, n)
    except topics_lib.TopicsError as e:
        raise CallerError(str(e)) from e
    if after:
        plan.notes.append(f"ADR-{n} follows ADR-{after} in the reading order; move its line in "
                          f"{topics_rel} (`reading:`) if it reads better elsewhere, "
                          f"then run make adr-index")
    return plan


def report_new(plan: Plan, dry_run: bool) -> int:
    verb = "would write" if dry_run else "wrote"
    for rel in plan.texts:
        print(f"{verb} {rel}", file=sys.stderr)
    for note in plan.notes:
        print(note, file=sys.stderr)
    if not dry_run:
        print("Next: regenerate the indexes (make adr-new does this for you): "
              "make adr-index planning-index; "
              "python3 scripts/tools/dx/generate_doc_map.py --generate --lang all. "
              "Then fill in both files (.agents/skills/vibe-adr-writing/SKILL.md).",
              file=sys.stderr)
    return EXIT_OK


def _section_map(items: list[str]) -> dict[str, str]:
    out = {}
    for item in items:
        old, sep, new = item.partition("=")
        if not sep or not old.strip() or not new.strip():
            raise CallerError(f"--section-map entry {item!r} is not OLD=NEW")
        out[old.strip()] = new.strip()
    return out


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    ap = ToolArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    nw = sub.add_parser("new", help="issue the next number of a topic and write the two skeletons")
    nw.add_argument("topic", help="a topic id of docs/adr/topics.yaml")
    nw.add_argument("title", help="the English title; the file name is derived from it")
    nw.add_argument("--title-zh", default="", help="the Chinese title (default: the English one)")
    nw.add_argument("--dry-run", action="store_true", help="list what would be written; write nothing")
    mv = sub.add_parser("move", help="move every reference of ADR-a to ADR-b")
    mv.add_argument("src", help="ADR-a")
    mv.add_argument("dst", help="ADR-b")
    mv.add_argument("--section-map", action="append", default=[], metavar="OLD=NEW",
                    help="rename a section of ADR-a on the way; repeatable")
    mv.add_argument("--dry-run", action="store_true", help="list what would change; write nothing")
    rs = sub.add_parser("rename-section", help="rename a section of an ADR and every reference to it")
    rs.add_argument("adr", help="ADR-n")
    rs.add_argument("old", help="the section token now (a number, a code or a heading name)")
    rs.add_argument("new", help="the section token after")
    rs.add_argument("--dry-run", action="store_true", help="list what would change; write nothing")
    args = ap.parse_args(argv)
    base = root if root is not None else REPO_ROOT
    if args.cmd == "new":
        plan = plan_new(base, args.topic, args.title, args.title_zh)
        status = report_new(plan, args.dry_run)
        if not args.dry_run:
            write_repo_artifacts([(base / rel, text.encode("utf-8"))
                                  for rel, text in plan.texts.items()])
        return status
    if args.cmd == "move":
        plan = plan_move(base, _number(args.src), _number(args.dst), _section_map(args.section_map))
    else:
        plan = plan_rename_section(base, _number(args.adr), args.old, args.new)
    status = report(plan, args.dry_run)
    if status == EXIT_OK and not args.dry_run:
        apply(base, plan)
    return status


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
