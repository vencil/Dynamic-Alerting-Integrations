"""How the repository cites an ADR, parsed in one place.

Two tools read ADR references and must agree on what one is:

* ``lint/check_adr_section_refs.py`` — every reference names a section that
  exists, and no reference is written in a form other than ``§``;
* ``dx/adr_refs.py`` — moves every reference of one ADR to another (merge,
  retirement, renumbering) and renames a section together with the references
  to it.

A reference has these shapes (the lint's docstring has the full rules):

* ``ADR-NNN`` alone, or with a section: ``ADR-NNN §<section>``, sections
  chained after it (``ADR-203 §2, §3``), a link between the two
  (``[ADR-404](../adr/404-….md) §Gateway``), or the section opening the next
  line of a comment or a paragraph;
* inside a section, a quoted name or an item number after the last section
  (``ADR-305 §9 item 8``);
* the markers of ``gen_adr_checks.py`` (``ADR-305/9.3b`` after ``adr-check``);
* the ADR's file: ``docs/adr/NNN-<slug>.md`` and its ``.en.md``, by any
  relative path.

The one form a reference may take to a part of a section is ``§``: the
others (``ADR-NNN Decision 9``, ``contract 4``, ``#6``, ``Capability B``)
are not checked against the ADR's headings, so they
go stale unseen. :data:`NON_SECTION` finds them.

Standard library only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

ADR_DIR = Path("docs/adr")

# An ADR file: NNN-<slug>.md, or its English copy NNN-<slug>.en.md.
ADR_FILE = re.compile(r"^(\d{3})-([a-z0-9][a-z0-9-]*?)(\.en)?\.md$")

# A section token: a number, a code (letters then a digit: D3, S6b-2), or a
# name running to the next space or punctuation.
_TOKEN = r"(?:\d+(?:\.\d+)*[a-z]?(?![A-Za-z])|[A-Za-z]{1,4}\d[\w-]*|[^\s,;:()（）、。，；：/\\\[\]{}\"'`*|<>]+)"
# ADR-NNN, then an optional 's, or the target of a markdown link whose text
# it is (``[ADR-404](../adr/404-….md)``), an optional space, then the first
# §section, which may open a link's text (``[§section](…)``).
LINK_TARGET = r"(?:'s|\]\([^)\s]*\))?"
REF = re.compile(r"ADR-(\d{3})" + LINK_TARGET + r"\s?\[?§\s?(" + _TOKEN + r")")
# A line that ends with ADR-NNN (or its link), and the comment prefix of the
# line after it: the reference may continue there.
REF_AT_EOL = re.compile(r"ADR-(\d{3})" + LINK_TARGET + r"\s*$")
COMMENT_PREFIX = re.compile(r"^\s*(?:#+|//+|--+|\*+|;+|>+)?\s*")
# Further sections chained after a reference: "、§3", ", §3", " / §3", " and §3".
CHAIN = re.compile(r"\s*(?:[、,，/]|\band\b|與|和|及)\s*§\s?(" + _TOKEN + r")")
# The section that opens a continuation line, after its comment prefix.
_LEADING_SECTION = re.compile(r"\[?§\s?(" + _TOKEN + r")")
# An adr-check marker: ADR-305/9.3b names section 9.
CHECK_MARKER = re.compile(r"ADR-(\d{3})/(\d+)(?=\.)")

# What a reference names inside its section: a quoted name, or an item
# number, right after its last section token.
_QUOTED = re.compile(r'[,，]?\s+["“「]([^"”」\n]{2,80})["”」]')
_QUOTE_OPEN = re.compile(r'[,，]?\s+["“「]([^"”」\n]{1,80})$')
_QUOTE_REST = re.compile(r'([^"”」\n]{0,80})["”」]')
_ITEM = re.compile(r"\s+(?:item\s?(\d+)|第\s?(\d+)\s?[項项条條點点])")
# A number of one or two digits right after a section's name: a numbered
# subsection of it. Not one: a date, a range, a decimal, a percentage, a count
# with its measure word.
_SUBSECTION = re.compile(r"\s(\d{1,2})(?![\d%]|[.\-/–]\d|\s*[個台次夜天筆條組輪支秒分時小週月年倍萬]|[A-Za-z])")
_LIST_ITEM = re.compile(r"^(\d+)\.\s")
_SPACES = re.compile(r"\s+")

HEADING = re.compile(r"^(#{2,6})\s+(.*?)\s*#*\s*$")
_LEAD_NUMBER = re.compile(r"^(\d+(?:\.\d+)*)[.)、：:]?(?:\s+|$)")
_LEAD_CODE = re.compile(r"^([A-Za-z]{1,4}\d[\w-]*)[.)：:]?(?:\s+|$)")
_MARKUP = re.compile(r"[*_`~]|\[([^\]]*)\]\([^)]*\)")
# Leading symbols a heading may open with (⚠️, ⛔, ✅ and the like): not part
# of its name.
_LEAD_SYMBOLS = re.compile(r"^[^\w(（\[]+")

# A reference to a part of an ADR in a form other than §: a word for a part
# with its number (``Decision 9``, ``decisions 3, 4``, ``決策 4``, ``決定 5``,
# ``contract 6``, ``point 7``, ``item 8``, ``section 9``, ``Part 1``),
# ``第 N`` (點, 項, 層, 節…), ``#N`` (one or two digits: an issue number has
# more), or ``Capability B``. Right after ``ADR-NNN`` (its link or 's), on the
# same line or across a line break. A § before the word does not make it
# one (``§決策 9`` names the whole 決策 section, not its item 9: that is
# ``§決策 第 9 點``). Not yet: ``step N`` / ``第 N 步``, the
# rollout steps of ADR-203 §7 (``ADR-203 step 4 (#2906)``), cited a few
# hundred times; what replaces them is decided with that ADR's rewrite.
_PART_WORDS = (
    r"[Dd]ecisions?|[Cc]ontracts?|[Pp]oints?|[Ii]tems?|[Ss]ections?"
    r"|[Pp]arts?|[Cc]lauses?|決策|決定|契約"
)
# Blanks (a no-break space too), or a line break with the next line's
# comment prefix.
_BREAK = r"(?:[ \t\u00a0]*\n[ \t\u00a0]*(?:#+|//+|--+|\*+|;+|>+)?[ \t\u00a0]*|[ \t\u00a0]+)"
# What may stand between ``ADR-NNN`` and the part: blanks, or ``的``, a colon
# or an opening parenthesis with blanks around them (``ADR-NNN 的決策 9``,
# ``ADR-NNN（決策 9）``, ``ADR-NNN: decision 9``).
_SEP = r"(?:" + _BREAK + r"|[ \t\u00a0]*(?:的|[:：(（])[ \t\u00a0]*)"
NON_SECTION = re.compile(
    r"ADR-(\d{3})" + LINK_TARGET + r"(?P<sep>" + _SEP + r")"
    r"(?P<form>§?[ \t\u00a0]?(?:" + _PART_WORDS + r")" + _BREAK + r"\d+"
    r"|第[ \t]*\d+(?![ \t]*步)"
    r"|#\d{1,2}(?!\d)"
    r"|[Cc]apabilit(?:y|ies)" + _BREAK + r"[A-Z](?!\w))"
)
NON_SECTION_HINT = (
    "cite the part as a section: ADR-NNN §<heading number or name>, and a list "
    "item in it as §<section> item N (第 N 項)"
)


@dataclass(frozen=True)
class Heading:
    number: str  # "7", "2.3", or ""
    code: str  # "D3" (lower-cased), or ""
    name: str  # the rest, lower-cased, markup removed


@dataclass(frozen=True)
class Section:
    heading: Heading
    items: frozenset[int]  # the numbers of its numbered list items
    text: str  # heading and body, markup and spaces removed, lower-cased
    file: str = ""  # the ADR file it is in
    pos: int = 0  # its place among that file's headings
    subs: frozenset[str] = frozenset()  # the numbers of its subsections


@dataclass(frozen=True)
class Reference:
    adr: str
    sections: list[str]
    quoted: str | None = None  # a quoted name after the last section
    item: int | None = None  # an item number after the last section
    quote_open: str | None = None  # a quote opened at the end of the line
    sub: str | None = None  # a bare number after the last section's name


@dataclass(frozen=True)
class SectionSpan:
    """Where a section token of a reference sits: line index, columns."""
    line: int
    start: int
    end: int
    adr: str
    token: str


def clean(text: str) -> str:
    return _LEAD_SYMBOLS.sub("", _MARKUP.sub(lambda m: m.group(1) or "", text).strip())


def flat(text: str) -> str:
    return _SPACES.sub("", clean(text)).lower()


def parse_heading(text: str) -> Heading:
    """Split a heading into its leading number, leading code and name."""
    text = clean(text)
    number = code = ""
    m = _LEAD_NUMBER.match(text)
    if m:
        number, text = m.group(1), text[m.end():]
    else:
        m = _LEAD_CODE.match(text)
        if m:
            code, text = m.group(1).lower(), text[m.end():]
    return Heading(number, code, text.strip().lower())


def heading_lines(lines: list[str]) -> list[tuple[int, int, str]]:
    """(line index, level, heading text) of every level-2+ heading outside
    fenced code blocks."""
    out: list[tuple[int, int, str]] = []
    fence = ""
    for i, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            fence = "" if fence == marker else (fence or marker)
            continue
        if fence:
            continue
        m = HEADING.match(line)
        if m:
            out.append((i, len(m.group(1)), m.group(2)))
    return out


def read_headings(path: Path) -> list[Heading]:
    """The level-2+ headings of a markdown file, outside fenced code blocks."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [parse_heading(text) for _, _, text in heading_lines(lines)]


def read_sections(path: Path) -> list[Section]:
    """Every level-2+ section of a markdown file, outside fenced code
    blocks: its heading, the numbers of its top-level numbered items and of
    its subsections, and its text up to the next heading of the same or a higher level (subsections
    included)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    heads = heading_lines(lines)
    out: list[Section] = []
    for k, (i, level, text) in enumerate(heads):
        end = next((j for j, lv, _ in heads[k + 1:] if lv <= level), len(lines))
        body = lines[i + 1:end]
        items = frozenset(int(m.group(1)) for b in body if (m := _LIST_ITEM.match(b)))
        subs = frozenset(h.number for j, _, t in heads[k + 1:] if j < end and (h := parse_heading(t)).number)
        out.append(Section(parse_heading(text), items, flat(" ".join([text, *body])), path.name, k, subs))
    return out


def adr_paths(root: Path, tracked: set[str] | None = None) -> list[Path]:
    """The ADR files under docs/adr (every language). With tracked, only the
    ones git tracks: an ADR left unstaged must not make a reference pass
    locally that fails on a clean checkout in CI."""
    out = []
    for p in sorted((root / ADR_DIR).glob("[0-9][0-9][0-9]-*.md")):
        if tracked is not None and (ADR_DIR / p.name).as_posix() not in tracked:
            continue
        out.append(p)
    return out


def load_adrs(root: Path, tracked: set[str] | None = None) -> dict[str, list[Heading]]:
    """ADR number → the headings of its files (every language)."""
    adrs: dict[str, list[Heading]] = {}
    for p in adr_paths(root, tracked):
        adrs.setdefault(p.name[:3], []).extend(read_headings(p))
    return adrs


def load_sections(root: Path, tracked: set[str] | None = None) -> dict[str, list[Section]]:
    """ADR number → the sections of its files (every language)."""
    out: dict[str, list[Section]] = {}
    for p in adr_paths(root, tracked):
        out.setdefault(p.name[:3], []).extend(read_sections(p))
    return out


def section_exists(headings: list[Heading], token: str) -> bool:
    """Whether token names one of headings: a number matches a heading
    numbered so, a code a heading that starts with it, a name a heading whose
    name starts with it, it with the name, or (three characters or more)
    holds it."""
    token = token.rstrip(".")
    if re.fullmatch(r"\d+(?:\.\d+)*", token):
        return any(h.number == token for h in headings)
    t = token.lower()
    for h in headings:
        if h.code and h.code == t:
            return True
        name = h.name
        if not name:
            continue
        if name.startswith(t) or (len(name) >= 2 and t.startswith(name)):
            return True
        if len(t) >= 3 and t in name:
            return True
    return False


def sections_after(m: re.Match[str], text: str) -> Reference:
    """The section a REF match names, those chained after it, and a quoted
    name, an item number or a subsection's number right after the last one."""
    tokens = [m.group(2)]
    pos = m.end()
    while True:
        c = CHAIN.match(text, pos)
        if not c:
            break
        tokens.append(c.group(1))
        pos = c.end()
    quoted = item = quote_open = sub = None
    if q := _QUOTED.match(text, pos):
        quoted = q.group(1)
    elif n := _ITEM.match(text, pos):
        item = int(n.group(1) or n.group(2))
    elif o := _QUOTE_OPEN.match(text, pos):
        quote_open = o.group(1)
    elif not tokens[-1][0].isdigit() and (s := _SUBSECTION.match(text, pos)):
        sub = s.group(1)
    return Reference(m.group(1), tokens, quoted, item, quote_open, sub)


def _close_quote(ref: Reference, next_line: str | None) -> Reference:
    """ref with a quote it opened at the end of its line closed on the next
    line, when the next line closes one."""
    if ref.quote_open is None or next_line is None:
        return ref
    rest = next_line[COMMENT_PREFIX.match(next_line).end():]
    m = _QUOTE_REST.match(rest)
    if not m:
        return ref
    return Reference(ref.adr, ref.sections, f"{ref.quote_open} {m.group(1)}", ref.item)


def references(line: str, next_line: str | None) -> list[Reference]:
    """Every §-reference one line makes, one broken onto the next line
    included."""
    refs = [_close_quote(sections_after(m, line), next_line) for m in REF.finditer(line)]
    eol = REF_AT_EOL.search(line)
    if eol and next_line is not None:
        rest = next_line[COMMENT_PREFIX.match(next_line).end():]
        joined = f"ADR-{eol.group(1)} {rest}"
        m = REF.match(joined)  # matches only when § (or [§) opens rest
        if m:
            refs.append(sections_after(m, joined))
    return refs


def inside_section(sections: list[Section], ref: Reference) -> str | None:
    """Why what ref names inside its last section is not there, or None."""
    if ref.quoted is None and ref.item is None and ref.sub is None:
        return None
    tok = ref.sections[-1]
    named = [s for s in sections if section_exists([s.heading], tok)]
    # A section named in one language only: the section at the same place in
    # a file where the token names nothing is the same section.
    places = {s.pos for s in named}
    files = {s.file for s in named}
    held = named + [s for s in sections if s.file not in files and s.pos in places]
    if ref.quoted is not None:
        want = flat(ref.quoted)
        if not any(want in s.text for s in held):
            return f'the quoted name "{ref.quoted}" is not in §{tok}'
    elif ref.item is not None:
        if not any(ref.item in s.items for s in held):
            return f"§{tok} has no item {ref.item}"
    else:
        # A section without numbered subsections: the number is prose.
        subs = {n for s in held for n in s.subs}
        if subs and ref.sub not in subs:
            return f"§{tok} has no subsection {ref.sub}"
    return None


def non_section_forms(text: str) -> list[tuple[int, str, str]]:
    """(line number, ADR number, the form as written) of every reference in
    text written in a form other than §, line breaks inside it folded."""
    out = []
    for m in NON_SECTION.finditer(text):
        lineno = text.count("\n", 0, m.start()) + 1
        out.append((lineno, m.group(1), _SPACES.sub(" ", m.group("form"))))
    return out


def section_spans(lines: list[str]) -> list[SectionSpan]:
    """Where every section token of every §-reference sits, a section on the
    line after ``ADR-NNN`` included, and the section number of an adr-check
    marker."""
    out: list[SectionSpan] = []
    for i, line in enumerate(lines):
        for m in REF.finditer(line):
            out.append(SectionSpan(i, m.start(2), m.end(2), m.group(1), m.group(2)))
            pos = m.end()
            while c := CHAIN.match(line, pos):
                out.append(SectionSpan(i, c.start(1), c.end(1), m.group(1), c.group(1)))
                pos = c.end()
        for m in CHECK_MARKER.finditer(line):
            out.append(SectionSpan(i, m.start(2), m.end(2), m.group(1), m.group(2)))
        eol = REF_AT_EOL.search(line)
        if eol and i + 1 < len(lines):
            nxt = lines[i + 1]
            p = COMMENT_PREFIX.match(nxt).end()
            s = _LEADING_SECTION.match(nxt, p)
            if s:
                adr = eol.group(1)
                out.append(SectionSpan(i + 1, s.start(1), s.end(1), adr, s.group(1)))
                pos = s.end()
                while c := CHAIN.match(nxt, pos):
                    out.append(SectionSpan(i + 1, c.start(1), c.end(1), adr, c.group(1)))
                    pos = c.end()
    return out
