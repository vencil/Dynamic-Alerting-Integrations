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
  status name (:data:`STATUS_EMOJI`).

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

_TOPIC_ID = re.compile(r"^[a-z][a-z0-9-]*$")

#: A one-line status section of an ADR, in either
#: language: the name in bold, an optional date in full- or half-width
#: parentheses, an optional successor.
STATUS_LINE = re.compile(
    r"^\*\*(?P<name>[A-Za-z][A-Za-z -]*?)\*\*"
    r"(?:\s*[（(]\d{4}-\d{2}-\d{2}[）)])?"
    r"(?:\s*→\s*ADR-\d{3})?$"
)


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
