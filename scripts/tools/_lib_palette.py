"""_lib_palette.py — the one definition of "a raw Tailwind palette class".

Raw Tailwind palette utilities (``text-gray-600``, ``bg-red-50``,
``text-white``) are hardcoded colors: they do NOT flip under
``[data-theme="dark"]``, whereas the ``--da-color-*`` tokens in
``docs/assets/design-tokens.css`` do. ADR-013 tracks the migration away from
them as a per-file count.

Two tools count them and must agree, so both import this module:

  scripts/tools/lint/check_design_token_usage.py
      rule (d): per-file count vs. ``tools/portal/palette-baseline.json``
      (an increase, an unrecorded decrease, a vanished file and a new file
      with palette classes all fail).
  scripts/tools/dx/scan_component_health.py
      the ``tailwind_palette`` field of each tool entry.

What counts
-----------
A utility prefix (``bg-``, ``text-``, ``border-`` ... see PALETTE_UTILITIES)
followed by either a Tailwind v3 default color family plus a shade
(``slate-50`` .. ``rose-950``) or ``white`` / ``black``. Responsive / state
prefixes (``md:``, ``hover:``) and opacity suffixes (``/50``) still match.
Text inside ``//`` and ``/* */`` comments and a leading YAML frontmatter
block is ignored. Where the comments are is asked of the portal's own
TypeScript parser (``lint/_ts_comment_free.mjs`` run by node), so the same
characters inside a string, a template literal, a regex or JSX text are
code, not a comment. No node or no typescript under ``tools/portal``
(``make portal-deps``) raises CommentScanUnavailable: no count, exit 2.

Waiver
------
A line carrying ``palette-ok: <reason>`` (in any comment form, e.g.
``// palette-ok: dark code preview`` or ``{/* palette-ok: dark code preview */}``
in JSX) is not counted. The marker counts only inside a comment (in a
string, ``title="palette-ok: x"``, it is text), and the reason needs a letter
or digit. There is no shade-based waiver.

A source the TypeScript parser reports a parse error for is no verdict
(CommentScanUnavailable, exit 2): its comments may not have been seen.

Known limit
-----------
This is a line-based regex: a class assembled from pieces at runtime
(``'bg-' + color + '-500'``, or a template literal) is invisible to it.
ADR-013 records the end state that closes that gap (restricting
``tailwind.config.theme.colors`` to tokens once the baseline reaches zero).
"""
from __future__ import annotations

import functools
import json
import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

#: Tailwind v3 default color families (every one in the default theme).
TAILWIND_COLOR_FAMILIES: Tuple[str, ...] = (
    "slate", "gray", "zinc", "neutral", "stone",
    "red", "orange", "amber", "yellow", "lime", "green", "emerald",
    "teal", "cyan", "sky", "blue", "indigo", "violet", "purple",
    "fuchsia", "pink", "rose",
)
#: Shade-less palette colors that do not flip either.
PALETTE_SINGLETONS: Tuple[str, ...] = ("white", "black")
#: Tailwind default shade steps.
PALETTE_SHADES: Tuple[str, ...] = (
    "50", "100", "200", "300", "400", "500", "600", "700", "800", "900", "950",
)
#: Utilities that take a color argument.
PALETTE_UTILITIES: Tuple[str, ...] = (
    "bg", "text", "border", "border-t", "border-r", "border-b", "border-l",
    "border-x", "border-y", "border-s", "border-e", "ring", "ring-offset", "from", "to", "via",
    "divide", "placeholder", "outline", "decoration", "accent", "caret",
    "fill", "stroke", "shadow",
)

#: The single palette constant. Longest utility first so ``ring-offset-``
#: wins over ``ring-``; the leading ``(?<![\w-])`` keeps words such as
#: ``translate`` from matching, the trailing ``(?![\w-])`` keeps
#: ``text-red-5000`` / ``bg-white-ish`` out.
PALETTE_CLASS_RE = re.compile(
    r"(?<![\w-])(?:"
    + "|".join(sorted((re.escape(u) for u in PALETTE_UTILITIES), key=len, reverse=True))
    + r")-(?:(?:"
    + "|".join(TAILWIND_COLOR_FAMILIES)
    + r")-(?:"
    + "|".join(PALETTE_SHADES)
    + r")|"
    + "|".join(PALETTE_SINGLETONS)
    + r")(?![\w-])"
)

#: Per-line waiver marker. It counts only inside a comment (the raw line has
#: it, the comment-free line does not), and its reason — the text after the
#: colon up to the end of the comment or line — needs at least one letter or
#: digit (``-`` or ``.`` alone is no reason).
PALETTE_WAIVER_RE = re.compile(r"palette-ok:(.*?)(?:\*/|$)")
_REASON_RE = re.compile(r"[^\W_]")

#: Which portal source files are scanned: what the portal build bundles.
#: build.mjs reads every entry under tools/portal/entries and follows its
#: imports into tools/portal/src, and its onLoad filter takes these four
#: suffixes. tests/lint/test_check_design_token_usage.py binds both to
#: build.mjs and to the hook's `files:` (TestScanScopeMatchesBuild).
PALETTE_ROOTS: Tuple[str, ...] = ("tools/portal/src", "tools/portal/entries")
PALETTE_SUFFIXES: Tuple[str, ...] = (".jsx", ".js", ".ts", ".tsx")


#: The node helper that blanks comments (the portal's TypeScript).
TS_COMMENT_HELPER = Path(__file__).resolve().parent / "lint" / "_ts_comment_free.mjs"
#: The portal package whose node_modules/typescript (and esbuild-shared.mjs)
#: the helper loads.
PORTAL_DIR = Path(__file__).resolve().parents[2] / "tools" / "portal"


class CommentScanUnavailable(Exception):
    """The TypeScript comment scan could not run: no node, typescript not
    installed under tools/portal (``make portal-deps``) or not the lockfile's
    version, or the helper's output had no proof. Callers exit 2."""


def code_lines_many(sources: Dict[str, str]) -> Dict[str, List[str]]:
    """Per source, one entry per line (``str.splitlines``) with the front
    matter emptied and every comment blanked, from ONE node run of the
    portal's TypeScript parser (``lint/_ts_comment_free.mjs``). ``sources``
    maps a label (its suffix picks JSX / JS parsing) to text. Line numbers
    are the file's. Raises CommentScanUnavailable when there is no verdict."""
    if not sources:
        return {}
    import _lib_engine  # local: _lib_engine imports nothing from here
    node = _lib_engine.locate("node")
    if isinstance(node, _lib_engine.NoVerdict):
        raise CommentScanUnavailable(f"{node.reason}; the palette count did not run")
    payload = [{"path": k, "source": v} for k, v in sources.items()]
    env = dict(os.environ, DA_PORTAL_DIR=str(PORTAL_DIR.resolve()))
    result = _lib_engine.run(
        node, "comment-free", [str(TS_COMMENT_HELPER)],
        stdin_text=json.dumps(payload), env=env, timeout=180,
        expect={"paths": list(sources)})
    if isinstance(result, _lib_engine.NoVerdict):
        raise CommentScanUnavailable(
            f"{result.message()}\nthe palette count did not run")
    unparsed = [f"{r['path']}:{r['error']}" for r in result.data if r.get("error")]
    if unparsed:
        # A file the parser could not read may have comments it never saw:
        # no verdict (as #4369's visible-text treats parseDiagnostics).
        raise CommentScanUnavailable(
            "typescript could not parse " + "; ".join(unparsed)
            + "\nthe palette count did not run")
    return {r["path"]: split_lines(r["code"]) for r in result.data}


def split_lines(text: str) -> List[str]:
    """Lines split on ``\n`` only. ``str.splitlines`` also breaks on
    ``\x0c``, ``\x85``, U+2028 and others, which the comment-free text no
    longer holds where they sat inside a comment, so the raw and the
    comment-free lines would not pair up. Both sides use this."""
    return text.split("\n")


def waiver_reason(line: str, code_line: str | None = None) -> str | None:
    """The reason of a ``palette-ok:`` waiver on ``line``, or None (see
    is_palette_waived)."""
    m = PALETTE_WAIVER_RE.search(line)
    if not m or not _REASON_RE.search(m.group(1)):
        return None
    if code_line is not None and "palette-ok:" in code_line:
        return None
    return m.group(1).strip()


def is_palette_waived(line: str, code_line: str | None = None) -> bool:
    """True when the raw ``line`` carries ``palette-ok: <reason>`` in a
    comment: ``code_line`` (the same line with comments blanked) no longer
    has the marker, and the reason has a letter or digit. Without
    ``code_line`` only the reason is checked."""
    return waiver_reason(line, code_line) is not None


def _scan(content: str, code_lines: List[str]):
    found: List[Tuple[int, str]] = []
    waivers: List[Tuple[int, str]] = []
    for i, line in enumerate(split_lines(content), 1):
        code = code_lines[i - 1]
        reason = waiver_reason(line, code)
        if reason is not None:
            waivers.append((i, reason))
            continue
        for m in PALETTE_CLASS_RE.finditer(code):
            found.append((i, m.group(0)))
    return found, waivers


def scan_palette_many(sources: Dict[str, str]):
    """Per source, ``(classes, waivers)``: every counted ``(line, class)``
    and every waived ``(line, reason)``, with one TypeScript run."""
    code = code_lines_many(sources)
    return {k: _scan(v, code[k]) for k, v in sources.items()}


def find_palette_classes_many(sources: Dict[str, str]) -> Dict[str, List[Tuple[int, str]]]:
    """``(line_number, class)`` for every counted palette class, per source,
    with one TypeScript run for all of them."""
    return {k: v[0] for k, v in scan_palette_many(sources).items()}


@functools.lru_cache(maxsize=256)
def _find_one(content: str, label: str) -> Tuple[Tuple[int, str], ...]:
    return tuple(find_palette_classes_many({label: content})[label])


def find_palette_classes(content: str, label: str = "source.jsx") -> List[Tuple[int, str]]:
    """``(line_number, class)`` for every counted palette class in one
    source (``label``'s suffix picks JSX or JS parsing)."""
    return list(_find_one(content, label))


def count_palette(content: str, label: str = "source.jsx") -> int:
    """Number of counted palette classes in ``content``."""
    return len(_find_one(content, label))


def iter_palette_files(root: Path) -> Iterable[Path]:
    """Every scanned source file under ``root``, sorted."""
    if not root.is_dir():
        return []
    return sorted(
        p for p in root.rglob("*")
        if p.is_file() and p.suffix in PALETTE_SUFFIXES
    )
