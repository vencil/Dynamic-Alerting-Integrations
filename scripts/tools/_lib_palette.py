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
block is ignored.

Waiver
------
A line carrying ``palette-ok: <reason>`` (in any comment form, e.g.
``// palette-ok: dark code preview`` or ``{/* palette-ok: dark code preview */}``
in JSX) is not counted. The reason is required. There is no shade-based
waiver.

Known limit
-----------
This is a line-based regex: a class assembled from pieces at runtime
(``'bg-' + color + '-500'``, or a template literal) is invisible to it.
ADR-013 records the end state that closes that gap (restricting
``tailwind.config.theme.colors`` to tokens once the baseline reaches zero).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, List, Tuple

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
    "border-x", "border-y", "ring", "ring-offset", "from", "to", "via",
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

#: Per-line waiver marker; a reason after the colon is mandatory (the
#: closing ``*/`` or ``}`` of an empty JSX comment does not count as one).
PALETTE_WAIVER_RE = re.compile(r"palette-ok:[ \t]*[^\s*/}]")

#: Which portal source files are scanned.
PALETTE_SUFFIXES: Tuple[str, ...] = (".jsx", ".js")


def strip_js_comments(content: str) -> List[str]:
    """Return one entry per line with comments and frontmatter blanked.

    ``//`` line comments (but not the ``//`` of ``https://``) and ``/* */``
    block comments are replaced by spaces, keeping columns and line count,
    so code on the same line as a trailing comment is still scanned. A
    leading YAML frontmatter block (``---`` .. ``---``) is blanked too:
    jsx-loader tools carry one. A ``/* token-exempt`` marker is kept
    verbatim so a caller can still see it.
    """
    raw_lines = content.splitlines()

    fm_end = -1
    if raw_lines and raw_lines[0].strip() == "---":
        for idx in range(1, len(raw_lines)):
            if raw_lines[idx].strip() == "---":
                fm_end = idx
                break

    out: List[str] = []
    in_block = False
    for li, line in enumerate(raw_lines):
        if fm_end != -1 and li <= fm_end:
            out.append(" " * len(line))
            continue
        buf = []
        i = 0
        n = len(line)
        while i < n:
            if in_block:
                end = line.find("*/", i)
                if end == -1:
                    buf.append(" " * (n - i))
                    i = n
                else:
                    buf.append(" " * (end + 2 - i))
                    i = end + 2
                    in_block = False
                continue
            if line.startswith("/* token-exempt", i) or line.startswith(
                "/*token-exempt", i
            ):
                buf.append(line[i:])
                i = n
                continue
            star = line.find("/*", i)
            slash = -1
            probe = i
            while True:
                cand = line.find("//", probe)
                if cand == -1:
                    break
                if cand > 0 and line[cand - 1] == ":":
                    probe = cand + 2
                    continue
                slash = cand
                break
            if slash != -1 and (star == -1 or slash < star):
                buf.append(line[i:slash])
                buf.append(" " * (n - slash))
                i = n
            elif star != -1:
                buf.append(line[i:star])
                buf.append("  ")
                i = star + 2
                in_block = True
            else:
                buf.append(line[i:])
                i = n
        out.append("".join(buf))
    return out


def is_palette_waived(line: str) -> bool:
    """True when the raw line carries a ``palette-ok: <reason>`` marker."""
    return bool(PALETTE_WAIVER_RE.search(line))


def find_palette_classes(content: str) -> List[Tuple[int, str]]:
    """Return ``(line_number, class)`` for every counted palette class."""
    found: List[Tuple[int, str]] = []
    lines = content.splitlines()
    code_lines = strip_js_comments(content)
    for i, line in enumerate(lines, 1):
        if is_palette_waived(line):
            continue
        for m in PALETTE_CLASS_RE.finditer(code_lines[i - 1]):
            found.append((i, m.group(0)))
    return found


def count_palette(content: str) -> int:
    """Number of counted palette classes in ``content``."""
    return len(find_palette_classes(content))


def iter_palette_files(root: Path) -> Iterable[Path]:
    """Every scanned source file under ``root``, sorted."""
    if not root.is_dir():
        return []
    return sorted(
        p for p in root.rglob("*")
        if p.is_file() and p.suffix in PALETTE_SUFFIXES
    )
