"""_lint_exemptions.py — the one in-repo place a lint finding is excused (#4887).

A lint finding that is legitimate is excused by an entry in
``lint-exemptions.toml`` at the repository root, reviewed in the diff like any
other change. Each entry names exactly one lint, one file and (optionally) one
literal piece of text::

    [[exemption]]
    lint = "codename-gate"
    path = "docs/adr/013-component-health-token-density-metric.md"
    match = "TRK-123"           # optional: omit to excuse the whole file
    reason = "why this finding is legitimate, in one line"
    tracking = 4887             # optional: the OPEN issue that will remove it

How an entry covers a finding
-----------------------------
Same ``lint``, the finding's repo-relative path equals ``path`` exactly (no
globs: a pattern keeps excusing files nobody reviewed), and ``match`` is a
substring of the text the lint reports for the finding (its line, snippet or
token — each lint documents which). Without ``match`` every finding of that
lint in that file is covered, the shape ruff's ``per-file-ignores`` has; it is
meant for lints whose finding *is* the file.

What keeps the file from drifting
---------------------------------
1. ``load_exemptions`` refuses a file it cannot read exactly: unknown keys,
   wrong types, an empty or placeholder ``reason``, a ``path`` that is not a
   plain repo-relative file path, duplicates, entries out of order. Callers turn
   :class:`ExemptionFileError` into rc 2 — an unreadable exemption file never
   reads as "nothing exempted" or "everything exempted".
2. ``check_lint_exemptions.py`` (pre-commit, every commit) checks each entry
   against the tree: ``path`` is a tracked file, ``match`` still occurs in it,
   and ``lint`` is a name some lint actually consumes. This is the staleness
   test that works for diff-only lints, which never see a line again once it
   is merged.
3. A lint that scanned a file *whole* passes that file to
   :meth:`LintExemptions.unmatched`; an entry for such a file that covered no
   finding is stale and fails the run, as PHPStan's
   ``reportUnmatchedIgnoredErrors`` does for its baseline.
4. ``tracking`` is checked to be an open issue by the scheduled
   ``check_blocker_tracking_open.py`` sweep (issue state lives outside the
   repo, so no PR gate can see it close).

Messages are English like the rest of ``scripts/tools``.
"""
from __future__ import annotations

import re
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
EXEMPTIONS_FILE = "lint-exemptions.toml"

_LINT_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_GLOB_CHARS = frozenset("*?[]{}")
_PLACEHOLDER_RE = re.compile(r"^<[^<>]*>$")
# Letters a font draws as blank: Hangul fillers and the blank braille pattern.
_BLANK_GLYPHS = frozenset("\u115f\u1160\u3164\uffa0\u2800")
_KEYS = ("lint", "path", "match", "reason", "tracking")
_REQUIRED = ("lint", "path", "reason")


class ExemptionFileError(ValueError):
    """The exemption file is missing, not TOML, or breaks the schema (rc 2)."""


@dataclass(frozen=True)
class Exemption:
    """One reviewed excuse for one lint's findings in one file."""
    lint: str
    path: str
    reason: str
    match: Optional[str] = None
    tracking: Optional[int] = None

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.lint, self.path, self.match or "")

    def covers(self, path: str, text: str) -> bool:
        return path == self.path and (self.match is None or self.match in text)

    def describe(self) -> str:
        where = self.path if self.match is None else f"{self.path} :: {self.match!r}"
        return f"[{self.lint}] {where}"


def _shows_a_glyph(text: str) -> bool:
    """True when *text* has a visible letter, digit, punctuation or symbol."""
    return any(unicodedata.category(ch)[0] in "LNPS" and ch not in _BLANK_GLYPHS
               for ch in text)


def _one_line(value: str) -> bool:
    return "\n" not in value and "\r" not in value


def _check_path(where: str, path: str) -> None:
    if not path or path != path.strip():
        raise ExemptionFileError(f"{where}: path must be non-empty with no surrounding spaces")
    if path.startswith("/") or "\\" in path:
        raise ExemptionFileError(f"{where}: path must be repo-relative and use '/': {path!r}")
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ExemptionFileError(f"{where}: path must be a plain file path "
                                 f"(no '.', '..' or empty segments): {path!r}")
    if _GLOB_CHARS & set(path):
        raise ExemptionFileError(f"{where}: path is one exact file, not a pattern: {path!r}")


def _entry(i: int, raw: object) -> Exemption:
    where = f"{EXEMPTIONS_FILE}: exemption #{i + 1}"
    if not isinstance(raw, dict):
        raise ExemptionFileError(f"{where}: must be a table")
    unknown = sorted(set(raw) - set(_KEYS))
    if unknown:
        raise ExemptionFileError(f"{where}: unknown key(s) {unknown}; allowed: {list(_KEYS)}")
    missing = [k for k in _REQUIRED if k not in raw]
    if missing:
        raise ExemptionFileError(f"{where}: missing required key(s) {missing}")
    for k in ("lint", "path", "match", "reason"):
        if k in raw and not isinstance(raw[k], str):
            raise ExemptionFileError(f"{where}: {k} must be a string")
    lint, path, reason = raw["lint"], raw["path"], raw["reason"]
    if not _LINT_RE.match(lint):
        raise ExemptionFileError(f"{where}: lint must be a kebab-case lint name: {lint!r}")
    _check_path(where, path)
    match = raw.get("match")
    if match is not None and (not match.strip() or not _one_line(match)):
        raise ExemptionFileError(f"{where}: match must be non-blank single-line text "
                                 "(omit it to excuse the whole file)")
    if not _one_line(reason) or not _shows_a_glyph(reason):
        raise ExemptionFileError(f"{where}: reason must be one line of visible text")
    if _PLACEHOLDER_RE.match(reason.strip()):
        raise ExemptionFileError(f"{where}: reason is still a placeholder: {reason!r}")
    tracking = raw.get("tracking")
    # bool is an int subclass: `tracking = true` must not read as issue #1.
    if tracking is not None and (isinstance(tracking, bool) or not isinstance(tracking, int)
                                 or tracking <= 0):
        raise ExemptionFileError(f"{where}: tracking must be a positive issue number")
    return Exemption(lint=lint, path=path, reason=reason.strip(), match=match,
                     tracking=tracking)


def parse_exemptions(text: str) -> tuple[Exemption, ...]:
    """Parse and validate the file's text. Raises :class:`ExemptionFileError`."""
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ExemptionFileError(f"{EXEMPTIONS_FILE}: not valid TOML: {exc}") from exc
    extra = sorted(set(doc) - {"exemption"})
    if extra:
        raise ExemptionFileError(f"{EXEMPTIONS_FILE}: only [[exemption]] tables are allowed, "
                                 f"found {extra}")
    raw = doc.get("exemption", [])
    if not isinstance(raw, list):
        raise ExemptionFileError(f"{EXEMPTIONS_FILE}: use [[exemption]], not [exemption]")
    entries = tuple(_entry(i, r) for i, r in enumerate(raw))
    seen: set = set()
    for e in entries:
        if e.key in seen:
            raise ExemptionFileError(f"{EXEMPTIONS_FILE}: duplicate entry {e.describe()}")
        seen.add(e.key)
    keys = [e.key for e in entries]
    if keys != sorted(keys):
        first = next(i for i in range(1, len(keys)) if keys[i] < keys[i - 1])
        raise ExemptionFileError(
            f"{EXEMPTIONS_FILE}: entries must be sorted by (lint, path, match); "
            f"{entries[first].describe()} belongs before {entries[first - 1].describe()}")
    return entries


def load_exemptions(root: Path = REPO_ROOT) -> tuple[Exemption, ...]:
    """Read ``lint-exemptions.toml`` under *root*. A missing file is an error."""
    try:
        text = (root / EXEMPTIONS_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ExemptionFileError(f"{EXEMPTIONS_FILE}: cannot read: {exc}") from exc
    return parse_exemptions(text)


@dataclass
class LintExemptions:
    """One lint's view of the exemption file, remembering which entries it used.

    ``LintExemptions("<lint-name>")`` — the string literal is how the
    exemption checker and the tests find every consumer, so pass it literally.
    """
    lint: str
    entries: Optional[Iterable[Exemption]] = None
    root: Path = REPO_ROOT
    _mine: tuple = field(init=False, repr=False)
    _used: set = field(init=False, repr=False, default_factory=set)

    def __post_init__(self) -> None:
        source = load_exemptions(self.root) if self.entries is None else self.entries
        self._mine = tuple(e for e in source if e.lint == self.lint)

    def exempt(self, path: str, text: str = "") -> Optional[Exemption]:
        """The entry covering this finding, or None. Records the use."""
        for e in self._mine:
            if e.covers(path, text):
                self._used.add(e.key)
                return e
        return None

    def unmatched(self, fully_scanned: Iterable[str]) -> list[Exemption]:
        """Entries for files this run read whole that covered no finding (stale)."""
        whole = set(fully_scanned)
        return [e for e in self._mine if e.path in whole and e.key not in self._used]

    @property
    def used(self) -> list[Exemption]:
        return [e for e in self._mine if e.key in self._used]


def stale_message(entries: Iterable[Exemption]) -> str:
    lines = [f"{EXEMPTIONS_FILE}: entries that no longer match any finding "
             "(delete them):"]
    lines += [f"  - {e.describe()}" for e in entries]
    return "\n".join(lines)
