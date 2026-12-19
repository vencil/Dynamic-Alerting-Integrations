#!/usr/bin/env python3
"""check_hub_badge_drift.py — refuse numbers written into the Hub's counts.

Every count the Hub (`docs/interactive/index.html`) shows is computed from
the data it counts: tools from dist/tool-registry.json, Rule Packs from
platform-data.json, flows from flows.json, per-phase badges from the
registry. A number typed into the page instead is right on the day it is
written and drifts after (the Hub once showed 45 cards under a "32 tools"
hero, a v2.6 badge on a 2.9 platform, and three different Rule Pack
counts). This lint refuses the typed-in forms.

What it flags
-------------
1. `N Tools` / `N 個工具` as a `*-badge` element's text or i18n value — use
   the `{N}` placeholder the i18n applier fills from the registry.
2. `N tools` / `N 個…工具` in the `hero-desc` i18n value — same placeholder.
3. Any digit in the static text of a hero element whose value comes from
   data: `class="stat-value"`, `class="hero-badge"`, `id="hero-desc"`.
   Their markup holds a placeholder ("—") or digit-free prose; the script
   writes the number once the data is read.

What it does NOT flag
---------------------
- Counts in comments or in unrelated strings and elements.
- The literal `{N}` placeholder.

Where: the Hub's markup, and for (1)–(2) the page scripts it loads
(`tools/portal/src/pages/hub-*.js`, read off its `<script src>` tags by
`_lib_portal_pages`): the i18n values live there since its code stopped
being inline (#4984).

Exemption: `<!-- hub-badge-drift: ignore -->` (in a page script:
`// hub-badge-drift: ignore`) within the 3 lines above the flagged line.

Usage
-----
  python3 scripts/tools/lint/check_hub_badge_drift.py

Exit codes:
  0 = no hardcoded counts found
  1 = at least one violation
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_portal_pages import page_scripts  # noqa: E402  (#4984)

REPO_ROOT = Path(__file__).resolve().parents[3]
HUB_HTML = REPO_ROOT / "docs" / "interactive" / "index.html"

# A hardcoded count adjacent to a `*-badge` id/key OR inside hero-desc.
# Patterns intentionally narrow — only catch the actual drift surface.
_RE_HARDCODED_BADGE_HTML = re.compile(
    r'id="[a-z]+-badge"[^>]*>\s*\d+\s+(Tools|個工具)'
)
_RE_HARDCODED_BADGE_I18N = re.compile(
    r"'[a-z]+-badge'\s*:\s*['\"]\d+\s+(Tools|個工具)"
)
_RE_HARDCODED_HERO_I18N = re.compile(
    r"'hero-desc'\s*:\s*['\"][^'\"]*?\b\d+\s+(tools|個[^'\"]*工具)"
)

# A hero element whose text the script computes, and its static content (up
# to the next tag). Attribute order varies, so the class/id is matched
# anywhere in the opening tag.
_RE_DATA_ELEMENT = re.compile(
    r'<(?P<tag>[a-z][a-z0-9]*)\b(?P<attrs>[^>]*)>(?P<text>[^<]*)', re.IGNORECASE
)
_DATA_ELEMENT_ATTRS = (
    (re.compile(r'\bclass="[^"]*\bstat-value\b'), "hero stat value"),
    (re.compile(r'\bclass="[^"]*\bhero-badge\b'), "hero badge"),
    (re.compile(r'\bid="hero-desc"'), "static hero-desc"),
)
_RE_DIGIT = re.compile(r"\d")
_RE_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)

_IGNORE_MARKER = "<!-- hub-badge-drift: ignore -->"
_IGNORE_MARKER_JS = "// hub-badge-drift: ignore"
_IGNORE_LOOKBACK_LINES = 3


def _line_is_ignored(lines: list[str], idx: int) -> bool:
    """True if any of the previous N lines carry the ignore marker."""
    start = max(0, idx - _IGNORE_LOOKBACK_LINES)
    return any(_IGNORE_MARKER in lines[i] or _IGNORE_MARKER_JS in lines[i]
               for i in range(start, idx))


def _display_path(path: Path) -> str:
    """Render path relative to REPO_ROOT when possible, else absolute.

    Tests scan synthetic files outside the repo (tmp_path); production
    runs scan REPO_ROOT/docs/interactive/index.html. Both must format
    cleanly without crashing.
    """
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def _scan_lines(path: Path, violations: list[str]) -> None:
    """The line patterns (1)–(2), over one file: the page or a script of it."""
    lines = path.read_text(encoding="utf-8").splitlines()
    display = _display_path(path)
    for i, line in enumerate(lines):
        if _line_is_ignored(lines, i):
            continue

        for rx, label in (
            (_RE_HARDCODED_BADGE_HTML, "static HTML *-badge"),
            (_RE_HARDCODED_BADGE_I18N, "i18n *-badge value"),
            (_RE_HARDCODED_HERO_I18N, "i18n hero-desc tool count"),
        ):
            if rx.search(line):
                violations.append(
                    f"{display}:{i + 1} hardcoded "
                    f"count in {label} — use {{N}} placeholder; counts "
                    f"are populated by renderTools() at fetch-time."
                )


def scan_hub(path: Path = HUB_HTML, scripts: list[Path] | None = None) -> list[str]:
    """Return list of violation messages (empty if clean).

    *scripts*: the page scripts to read with the page; by default the ones
    the real Hub loads (a synthetic page elsewhere loads none).
    """
    if not path.exists():
        return [f"ERROR: {path} not found"]
    if scripts is None:
        scripts = page_scripts(path) if path.resolve() == HUB_HTML.resolve() else []

    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    violations: list[str] = []
    display = _display_path(path)
    for f in [path, *scripts]:
        _scan_lines(f, violations)

    # Element scan over the whole text: hero-desc's prose sits on the lines
    # after its opening tag. Comments are blanked (same length) so a
    # commented-out element is not read and line numbers stay put.
    scannable = _RE_COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), text)
    for m in _RE_DATA_ELEMENT.finditer(scannable):
        label = next(
            (lbl for rx, lbl in _DATA_ELEMENT_ATTRS if rx.search(m.group("attrs"))),
            None,
        )
        if label is None:
            continue
        digit = _RE_DIGIT.search(m.group("text"))
        if digit is None:
            continue
        idx = scannable.count("\n", 0, m.start("text") + digit.start())
        if _line_is_ignored(lines, idx):
            continue
        violations.append(
            f"{display}:{idx + 1} number written in the {label} "
            f"({m.group('text').strip()[:40]!r}) — leave a placeholder; "
            f"the Hub script writes the value from the data it counts."
        )
    return violations


def main() -> int:
    parser = ToolArgumentParser(
        description=(
            "Detect counts written into the Hub UI "
            "(docs/interactive/index.html) instead of computed from data: "
            "badge/hero-desc counts use the {N} placeholder, hero stats and "
            "badge hold no number."
        ),
    )
    parser.parse_args()

    violations = scan_hub()
    if not violations:
        print(f"OK: {_display_path(HUB_HTML)} has no hardcoded counts.")
        return EXIT_OK

    print(f"FAIL: {len(violations)} hardcoded count(s):", file=sys.stderr)
    for v in violations:
        print(f"  - {v}", file=sys.stderr)
    print(
        "\nFix: replace the literal `N Tools` / `N 個工具` with `{N} Tools` "
        "/ `{N} 個工具` (filled from the registry by the Hub i18n applier); "
        "in a hero stat or badge, leave \"—\" or digit-free text and let "
        "the Hub script write the number from the data it counts.",
        file=sys.stderr,
    )
    return EXIT_VIOLATION


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
