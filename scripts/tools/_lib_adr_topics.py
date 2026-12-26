"""ADR numbering and status conventions, read in one place.

``docs/adr/topics.yaml`` divides the ADR numbers into topic ranges and keeps,
per topic, the highest number issued so far (``issued``). Two tools read it
and must agree on what it says:

* ``dx/generate_adr_index.py`` — groups the index by topic and checks every
  ADR against these conventions;
* ``dx/adr_refs.py new`` (``make adr-new``) — issues the next number of a
  topic, writes the two skeleton files and raises ``issued``.

The conventions an ADR keeps:

* its number lies inside one topic's range and is not above that topic's
  ``issued``;
* its file name is ``<number>-<slugify(English title)>.md``, the slug of the
  title's main clause, so the name changes only when that clause does;
* its status section is one line: ``**Accepted**（YYYY-MM-DD）`` in Chinese,
  ``**Accepted** (YYYY-MM-DD)`` in English, optionally followed by
  ``→ ADR-NNN`` (the successor). No emoji: the index derives it from the
  status name (:data:`STATUS_EMOJI`);
* its ``##`` sections come in the order of :data:`SECTIONS`, under those
  exact names, so a reader finds the same thing in the same place in every
  ADR (:func:`section_problems`).

The same file holds the reading order (``reading:``): sections, each with the
sentences that lead into it and its ADRs in order. A number identifies an
ADR; it says nothing about when to read it. The index generator renders the
READMEs' reading guide and the site nav from it, and requires every ADR to
be in it exactly once (:func:`reading_problems`); ``adr_refs.py`` keeps the
list current when an ADR is opened or merged away.

``issued`` only grows: a number is never issued twice, not even after its ADR
is deleted, so an old link or search result never lands on another decision.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from _lib_yaml_strict import strict_safe_load

TOPICS_FILE = Path("docs/adr/topics.yaml")

#: The lowest number a topic may own. Numbers below it are the retired,
#: un-grouped numbering: no ADR has one any more and none is issued.
FIRST_TOPIC_NUMBER = 100
LAST_NUMBER = 999

#: The index's status emoji, by the frontmatter status name. An ADR writes
#: the name only; the emoji is the index's to choose, so all ADRs agree.
STATUS_EMOJI = {
    "proposed": "🟡",
    "accepted": "✅",
    "in-progress": "🔵",
    "done": "✅",
    "superseded": "⚪",
    "abandoned": "❌",
}

_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_H2 = re.compile(r"^##(?!#)\s*(\S.*?)(?:\s+#+)?\s*$")
_COMMENT_START = re.compile(r"^ {0,3}<!--")

_TOPIC_ID = re.compile(r"^[a-z][a-z0-9-]*$")

#: A one-line status section of an ADR, in either
#: language: the name in bold, an optional date in full- or half-width
#: parentheses, an optional successor.
STATUS_LINE = re.compile(
    r"^\*\*(?P<name>[A-Za-z][A-Za-z -]*?)\*\*"
    r"(?:\s*[（(]\d{4}-\d{2}-\d{2}[）)])?"
    r"(?:\s*→\s*ADR-\d{3})?$"
)


#: The sections every ADR has, in order, by language. ``make adr-new`` writes
#: its skeletons from this and ``adr-index-check`` holds every ADR to it.
SECTIONS = {
    "zh": ("狀態", "決策摘要", "背景", "決策", "後果與已知限制", "考慮過的替代方案", "相關"),
    "en": ("Status", "Decision in brief", "Background", "Decision",
           "Consequences and known limitations", "Alternatives considered", "Related"),
}
#: Optional: the terms the rest of the ADR uses, right before the background.
TERMS = {"zh": "名詞", "en": "Terms"}


class TopicsError(ValueError):
    """``topics.yaml`` is missing, unreadable or breaks one of its rules."""


@dataclass(frozen=True)
class Topic:
    id: str
    lo: int
    hi: int
    zh: str
    en: str
    issued: int

    def owns(self, number: int) -> bool:
        return self.lo <= number <= self.hi


def parse_topics(text: str, where: str = str(TOPICS_FILE)) -> list[Topic]:
    """The topics of a ``topics.yaml`` text, validated. Raises TopicsError."""
    try:
        data = strict_safe_load(text)
    except Exception as e:  # yaml.YAMLError and the duplicate-key refusal
        raise TopicsError(f"{where}: not readable YAML: {e}") from e
    items = data.get("topics") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        raise TopicsError(f"{where}: needs a non-empty `topics:` list")
    out: list[Topic] = []
    for i, item in enumerate(items):
        at = f"{where}: topics[{i}]"
        if not isinstance(item, dict):
            raise TopicsError(f"{at} is not a mapping")
        tid, rng, issued = item.get("id"), item.get("range"), item.get("issued")
        if not isinstance(tid, str) or not _TOPIC_ID.match(tid):
            raise TopicsError(f"{at}: `id` must be kebab-case, got {tid!r}")
        if (not isinstance(rng, list) or len(rng) != 2
                or not all(type(x) is int for x in rng)):
            raise TopicsError(f"{at} ({tid}): `range` must be [lo, hi] integers")
        lo, hi = rng
        if not FIRST_TOPIC_NUMBER <= lo <= hi <= LAST_NUMBER:
            raise TopicsError(f"{at} ({tid}): range {rng} must lie within "
                              f"{FIRST_TOPIC_NUMBER}..{LAST_NUMBER}")
        if type(issued) is not int or not lo - 1 <= issued <= hi:
            raise TopicsError(f"{at} ({tid}): `issued` must be an integer in "
                              f"{lo - 1}..{hi} ({lo - 1} = none issued yet), got {issued!r}")
        for key in ("zh", "en"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise TopicsError(f"{at} ({tid}): `{key}` (the topic's name) is missing")
        out.append(Topic(tid, lo, hi, item["zh"].strip(), item["en"].strip(), issued))
    seen: set[str] = set()
    for t in out:
        if t.id in seen:
            raise TopicsError(f"{where}: topic id {t.id!r} appears twice")
        seen.add(t.id)
    ordered = sorted(out, key=lambda t: t.lo)
    for a, b in zip(ordered, ordered[1:]):
        if b.lo <= a.hi:
            raise TopicsError(f"{where}: ranges of {a.id!r} and {b.id!r} overlap")
    # The reader accepts only what the writer edits correctly. set_issued
    # works on lines, so prove it on this very text: change each topic's
    # counter, read the result back, and require that exactly that field
    # moved. Any layout it would miss or mis-edit (a nested `issued:`, an
    # `id` that does not open its item, a block scalar holding such a line)
    # is refused here, before `adr-new` can write half of an allocation.
    for i, t in enumerate(items):
        tid = t["id"]
        try:
            edited = strict_safe_load(set_issued(text, tid, t["issued"] + 1))
            expected = {**data, "topics": [dict(x) for x in items]}
            expected["topics"][i]["issued"] = t["issued"] + 1
            ok = edited == expected
        except Exception:  # TopicsError, or the edit broke the YAML
            ok = False
        if not ok:
            raise TopicsError(
                f"{where}: topic {tid!r} is laid out in a way the allocator cannot "
                f"update; start each list item with `- id: <id>` and put the "
                f"topic's own `issued: N` on a line of its own, with no other "
                f"`issued:` line inside the item")
    return ordered


def load_topics(root: Path) -> list[Topic]:
    path = root / TOPICS_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise TopicsError(f"{TOPICS_FILE}: cannot read: {e}") from e
    return parse_topics(text)


@dataclass(frozen=True)
class Section:
    """One section of the reading order: its name, the sentences that lead
    into it, and the numbers of its ADRs in reading order."""
    id: str
    zh: str
    en: str
    intro_zh: str
    intro_en: str
    adrs: "tuple[str, ...]"


_READING_ITEM = re.compile(r"^ADR-(\d{3})$")
#: One ADR of the reading order, on a line of its own.
_READING_LINE = re.compile(r"^(\s*-\s+)ADR-(\d{3})(\s*(?:#.*)?)$")


def parse_reading(text: str, where: str = str(TOPICS_FILE)) -> list[Section]:
    """The `reading:` sections of a ``topics.yaml`` text, in order; [] when it
    has none. Raises TopicsError for a malformed one. Whether the sections
    cover the ADRs is :func:`reading_problems`'s question."""
    try:
        data = strict_safe_load(text)
    except Exception as e:  # yaml.YAMLError and the duplicate-key refusal
        raise TopicsError(f"{where}: not readable YAML: {e}") from e
    if not isinstance(data, dict) or "reading" not in data:
        return []
    items = data["reading"]
    if not isinstance(items, list) or not items:
        raise TopicsError(f"{where}: `reading:` must be a non-empty list of sections")
    out: list[Section] = []
    for i, item in enumerate(items):
        at = f"{where}: reading[{i}]"
        if not isinstance(item, dict):
            raise TopicsError(f"{at} is not a mapping")
        sid = item.get("id")
        if not isinstance(sid, str) or not _TOPIC_ID.match(sid):
            raise TopicsError(f"{at}: `id` must be kebab-case, got {sid!r}")
        if any(s.id == sid for s in out):
            raise TopicsError(f"{where}: reading section {sid!r} appears twice")
        words = {}
        for key in ("zh", "en", "intro_zh", "intro_en"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise TopicsError(f"{at} ({sid}): `{key}` is missing")
            words[key] = item[key].strip()
            if "\n" in words[key]:
                raise TopicsError(f"{at} ({sid}): `{key}` must be one paragraph")
        # Folding a Chinese paragraph over several lines leaves a space at
        # each break; the text has none there.
        words["intro_zh"] = re.sub(r"(?<=[^\x00-\x7f]) (?=[^\x00-\x7f])", "", words["intro_zh"])
        adrs = item.get("adrs")
        if not isinstance(adrs, list) or not adrs:
            raise TopicsError(f"{at} ({sid}): `adrs` must list at least one ADR; "
                              f"remove the section when its last ADR is gone")
        numbers = []
        for a in adrs:
            m = _READING_ITEM.match(a) if isinstance(a, str) else None
            if not m:
                raise TopicsError(f"{at} ({sid}): `adrs` holds {a!r}; write `- ADR-NNN`")
            numbers.append(m.group(1))
        out.append(Section(sid, adrs=tuple(numbers), **words))
    # The editors below work on lines: refuse a layout they would not see
    # (a flow list, a quoted item), or an item they would take for one.
    written = [m.group(2) for ln in text.split("\n") if (m := _READING_LINE.match(ln))]
    if written != [n for s in out for n in s.adrs]:
        raise TopicsError(f"{where}: write each ADR of `reading:` on a line of its own, "
                          f"`- ADR-NNN`, and no such line elsewhere")
    return out


def reading_problems(sections: "list[Section]", numbers: "list[str]") -> "list[str]":
    """One line per ADR that is not in the reading order exactly once, and per
    listed number that is no ADR. *numbers* are the ADRs that exist."""
    listed = [n for s in sections for n in s.adrs]
    fix = f"edit `reading:` in {TOPICS_FILE}"
    out = [f"ADR-{n}: is not in the reading order — add it where it reads best ({fix})"
           for n in sorted(set(numbers) - set(listed))]
    out += [f"ADR-{n}: is in the reading order {listed.count(n)} times ({fix})"
            for n in sorted(set(listed)) if listed.count(n) > 1]
    out += [f"ADR-{n}: is in the reading order but has no file ({fix})"
            for n in sorted(set(listed) - set(numbers))]
    return out


def insert_reading(text: str, topic: Topic, number: int) -> "tuple[str, str | None]":
    """*text* with ADR-*number* added to the reading order, and the ADR it was
    put after: the highest-numbered one of the same topic, or the last of the
    list when the topic has none there. Unchanged (and None) when the file
    keeps no reading order. The place is a start, not a judgement. Raises
    TopicsError when the added line is not read back as an ADR."""
    lines = text.split("\n")
    at = [(i, m) for i, ln in enumerate(lines) if (m := _READING_LINE.match(ln))]
    if not at:
        return text, None
    same = [(i, m) for i, m in at if topic.owns(int(m.group(2)))]
    i, m = max(same, key=lambda x: int(x[1].group(2))) if same else at[-1]
    lines.insert(i + 1, f"{m.group(1)}ADR-{number:03d}")
    new = "\n".join(lines)
    parse_reading(new)
    return new, m.group(2)


def drop_reading(text: str, number: str) -> str:
    """*text* without the reading-order line of ADR-*number*. Raises
    TopicsError when that leaves a section with no ADR."""
    new = "\n".join(ln for ln in text.split("\n")
                    if not ((m := _READING_LINE.match(ln)) and m.group(2) == number))
    if new != text:
        parse_reading(new)
    return new


def topic_for(topics: list[Topic], number: int) -> "Topic | None":
    return next((t for t in topics if t.owns(number)), None)


#: Where a title's main clause ends: a colon, comma or semicolon followed by
#: a space, a spaced dash, or an opening parenthesis.
_CLAUSE_END = re.compile(r"[:,;：，；](?=\s)|\s[—–-]\s|\s?[(（]")


def slugify(title: str) -> str:
    """The file-name slug of an English title: its main clause (a title that
    states the whole decision would make a 150-character file name) in lower
    case, every run of characters other than ASCII letters and digits turned
    into one ``-``. A title that opens with a parenthesis is taken whole."""
    whole = title.strip()
    clause = _CLAUSE_END.split(whole, maxsplit=1)[0]
    return re.sub(r"[^a-z0-9]+", "-", (clause or whole).lower()).strip("-")


_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_TITLE_PREFIX = re.compile(r"^ADR-\d+[:：]\s*")


def adr_title(text: str) -> str:
    """The title of an ADR file's text, read from its YAML frontmatter as the
    index reads it, without the ``ADR-NNN:`` prefix; "" when there is none."""
    m = _FRONTMATTER.match(text)
    try:
        meta = strict_safe_load(m.group(1)) if m else None
    except Exception:  # yaml.YAMLError and the duplicate-key refusal
        return ""
    title = meta.get("title") if isinstance(meta, dict) else None
    return _TITLE_PREFIX.sub("", title.strip()).strip() if isinstance(title, str) else ""


def set_issued(text: str, topic_id: str, value: int) -> str:
    """*text* (a ``topics.yaml``) with *topic_id*'s ``issued`` set to *value*,
    every other byte kept, comments included. The id may be quoted and
    followed by a comment; each topic's ``id`` must open its list item and
    its ``issued`` stand on a line of its own, as :func:`parse_topics`'s
    output is written in the repository."""
    lines = text.split("\n")
    id_line = re.compile(rf"""^\s*-\s+id:\s*(['"]?){re.escape(topic_id)}\1\s*(?:#.*)?$""")
    start = next((i for i, ln in enumerate(lines) if id_line.match(ln)), None)
    if start is None:
        raise TopicsError(f"{TOPICS_FILE}: no `- id: {topic_id}` line")
    for i in range(start + 1, len(lines)):
        if re.match(r"^\s*-\s", lines[i]):
            break
        m = re.match(r"^(\s*issued:\s*)\d+(\s*(?:#.*)?)$", lines[i])
        if m:
            lines[i] = f"{m.group(1)}{value}{m.group(2)}"
            return "\n".join(lines)
    raise TopicsError(f"{TOPICS_FILE}: topic {topic_id!r} has no `issued: N` line")


def section_names(text: str) -> "list[str]":
    """The ``##`` headings of an ADR, in order, as the site renders them.

    Code blocks and HTML comments hold none; ``##X`` and ``## X ##`` are the
    heading X. One pass, so a ``<!--`` inside a code block opens no comment
    and a fence inside a comment opens no code block."""
    out, fence, comment = [], "", False
    for line in text.splitlines():
        if comment:
            comment = "-->" not in line
            continue
        m = _FENCE.match(line)
        if fence:
            if m and m.group(1).startswith(fence) and not line.strip().strip(fence[0]):
                fence = ""
        elif m:
            fence = m.group(1)
        elif _COMMENT_START.match(line):
            comment = "-->" not in line
        elif h := _H2.match(line):
            out.append(h.group(1))
    return out


def section_problems(text: str, lang: str) -> "list[str]":
    """How the ``##`` sections of an ADR break :data:`SECTIONS`.

    An ADR may have sections of its own, after the decision and before the
    last section; ahead of the decision only :data:`TERMS` may stand."""
    want, terms = SECTIONS[lang], TERMS[lang]
    names = section_names(text)
    order = " → ".join(want)
    out = [f"has no `## {n}` (the order is {order})" for n in want if n not in names]
    out += [f"has `## {n}` more than once" for n in (*want, terms) if names.count(n) > 1]
    if out:
        return out
    if [n for n in names if n in want] != list(want):
        return [f"sections are out of order; the order is {order}"]
    head = names[:names.index(want[3])]
    if [n for n in head if n != terms] != list(want[:3]):
        extra = ", ".join(f"`## {n}`" for n in head if n not in (*want, terms))
        out.append(f"{extra} must come after `## {want[3]}`")
    if terms in names and names.index(terms) != 2:
        out.append(f"`## {terms}` must come right before `## {want[2]}`")
    if names[-1] != want[-1]:
        out.append(f"`## {want[-1]}` must be the last section, not `## {names[-1]}`")
    return out
