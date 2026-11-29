#!/usr/bin/env python3
"""check_design_token_usage.py — JSX 設計 token 使用完整性 lint

掃描 JSX 工具檔案, 檢測:
  (a) hardcoded hex 色碼（應使用 var(--da-color-*) token）
  (b) hardcoded px 數值在 style object 中（應使用 --da-space-* 或 --da-font-size-* token）
  (c) 飽和語意 error/warning token 當「前景文字色」（--da-color-error/-warning）
      兩種形態：(c1) Tailwind className `text-[color:…]`；(c2) inline style /
      colors-map 前景鍵（color: / text: / textColor:）吃裸 token — 含
      ternary/conditional 值（如 `color: cond ? 'var(--da-color-error)' : …`），
      值範圍 bound 在該屬性內（遇 `,`/`;`/`}`/換行 即止）以免誤扣鄰屬性；
      變數間接（`color: c`）屬 #1075 範圍，line-based lint 不涵蓋。
      — 淺色主題對比 3.76:1 / 2.15:1 < AA 4.5:1（WCAG 1.4.3）；應改 AA 版
      `-error-text` / `-warning-text`。#885/#904 的 stroke-as-text 類，codify 防復發。
  (d) raw Tailwind palette class（任何 Tailwind 預設色系加色階，以及 white／black；
      定義在 scripts/tools/_lib_palette.py，與 scan_component_health.py 共用）。
      深色主題下不翻色。以每檔計數 ratchet 比對 tools/portal/palette-baseline.json。

例外規則:
  - 行末註解 /* token-exempt */ 豁免整行（只對 (a)(b)(c)）
  - 同一行註解寫 palette-ok: <理由> 豁免該行的 (d)（理由必填）
  - // 單行註解中的 hex 不檢查
  - #fff 和 #000 過於常見，不檢查
  - 0px, 1px, 2px（邊框 / hairline）不檢查
  - design-tokens.css 本身不掃描（定義端）

Lint class & scope (lint-policy.md §3)
--------------------------------------
Class **(b)** — negative pattern + token-exempt allowlist.
Rules (a)(b)(c) default scope: **diff-only** — only lines ADDED in current
diff vs base emit findings. Override with --full-scan for periodic manual
audit. Scanned files: .jsx under tools/portal/src/interactive/tools and
tools/portal/src/getting-started.

Rule (d) is a per-file count ratchet and ALWAYS counts every .jsx / .js file
under tools/portal/src. It fails when a file's count rises above the
baseline, when it drops below the baseline without the baseline being
updated, when the baseline lists a file that no longer exists, and when a
file missing from the baseline has any palette class. In diff mode the
baseline itself is also compared with the one committed at the diff base:
an entry above the base's, or a new entry > 0, fails when the lines this
diff added to that file (git diff -M, rename detection) carry a palette
class, so --update-baseline cannot launder a new class. A rise with no
palette on added lines (a moved file, a change in what counts) is printed
as a note and allowed. A base without the file sets the first ceiling (no
comparison); a base that cannot be read is exit 2. After removing palette classes, run
--update-baseline and commit the baseline. Comments are located by the
portal's TypeScript parser (node; no node or typescript = exit 2). A class
built by string concatenation is not seen.

Bypass (per lint-policy.md §4), rules (a)(b)(c) only:
    Add to PR description body:
        bypass-lint: design-token-usage
        reason: <≥30 words explaining why this case is legitimate>
    Rule (d) cannot be bypassed: a bypassed increase would merge and then
    fail every later run on main. Use `palette-ok: <reason>` per line.

用法:
    # Diff-only (default; CI sets LINT_DIFF_BASE / GITHUB_BASE_REF)
    python3 scripts/tools/lint/check_design_token_usage.py [--ci]

    # Full-scan (manual audit)
    python3 scripts/tools/lint/check_design_token_usage.py --full-scan [--ci]

    # Rewrite the palette baseline after removing palette classes
    python3 scripts/tools/lint/check_design_token_usage.py --update-baseline
"""

import argparse
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Tuple

# Make stdout tolerate non-ASCII on Windows shells (cp950 / cp1252) — output
# uses ✓ + Chinese strings which crash on cp-default consoles otherwise.
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

# Helpers from this lint family
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_palette import (  # noqa: E402  (#4292: one palette definition)
    CommentScanUnavailable,
    find_palette_classes_many,
    iter_palette_files,
)
from _lint_helpers import (  # noqa: E402
    DiffBaseMissingError,
    get_diff_added_lines,
    parse_bypass_tag,
    resolve_diff_base_labeled,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
# TRK-242 monorepo restructure: portal source moved from docs/ to
# tools/portal/src/. These dirs were left stale at docs/interactive/tools +
# docs/getting-started — neither holds .jsx anymore, so the lint silently
# scanned ZERO files and always passed (#444 Phase 0 keystone fix). Aligns with
# check_tool_registry_jsx_parity.py's JSX_ROOT = tools/portal/src.
JSX_TOOLS_DIR = REPO_ROOT / "tools" / "portal" / "src" / "interactive" / "tools"
WIZARD_DIR = REPO_ROOT / "tools" / "portal" / "src" / "getting-started"
DESIGN_TOKENS = REPO_ROOT / "docs" / "assets" / "design-tokens.css"
# Rule (d) scans the whole portal source tree (.jsx AND .js) on every run and
# compares per-file counts with this baseline (#4292).
PORTAL_SRC = REPO_ROOT / "tools" / "portal" / "src"
PALETTE_BASELINE = REPO_ROOT / "tools" / "portal" / "palette-baseline.json"
PALETTE_BASELINE_REL = "tools/portal/palette-baseline.json"
# Rules (a)(b)(c) scan .jsx only (rule (d) alone also scans .js).
SCAN_SUFFIXES = (".jsx",)


# ---------------------------------------------------------------------------
# Scanners
# ---------------------------------------------------------------------------

# A line is exempt if it carries /* token-exempt */ OR the reasoned form
# /* token-exempt: <reason> */. Requiring the bare string only (the old
# behaviour) silently dropped reasoned markers — every "/* token-exempt:
# category colors */" was ignored and the finding still fired. Accepting the
# reasoned form *encourages* authors to document WHY a value is exempt.
_EXEMPT_RE = re.compile(r"/\*\s*token-exempt\b")


def _is_exempt(line: str) -> bool:
    return bool(_EXEMPT_RE.search(line))


def _strip_comments(content: str) -> List[str]:
    """Return per-line code with // line comments and /* */ block comments
    blanked out (replaced by spaces, preserving column positions and line
    count). This stops false positives where a hex-shaped token sits inside a
    comment — most commonly issue/PR references like `(extracted in PR #153)`
    inside a multi-line /* ... */ doc block, which the old per-line
    startswith("*") check could not see (continuation lines don't start with
    '*'). A /* token-exempt */ marker is preserved verbatim so the exempt
    check still sees it.

    Blanking (not deleting) keeps each line's other code intact, so a real
    violation on the same line as a trailing comment is still caught, e.g.
    ``color: '#abcdef' /* note */`` still reports #abcdef.

    Leading YAML frontmatter (a ``---`` fence at the very top of the file
    through the closing ``---``) is also blanked: jsx-loader tools carry a
    metadata block whose prose routinely contains issue refs like ``PR #158``
    that are hex-shaped but obviously not colors.
    """
    raw_lines = content.splitlines()

    # Blank a leading YAML frontmatter block (--- ... ---).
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
            # not in a block comment
            # token-exempt marker: keep the rest of the line verbatim so
            # _is_exempt() still matches it.
            if line.startswith("/* token-exempt", i) or line.startswith(
                "/*token-exempt", i
            ):
                buf.append(line[i:])
                i = n
                continue
            star = line.find("/*", i)
            # Find a // that starts a line comment, skipping :// (URL schemes
            # like https://) so we don't mistake a URL for a comment and blank
            # out the rest of the line (which would hide real violations after
            # it). A bare // not preceded by ':' is treated as a comment.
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
            # whichever comment opener comes first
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


def check_hardcoded_hex_colors(content: str, filename: str) -> List[Dict]:
    """Scan for hardcoded hex colors that should use --da-color-* tokens.

    Returns list of {line_num, hex, context}.
    """
    issues = []

    # Hex color pattern: exactly 3, 4, 6, or 8 hex digits after #
    # Use negative lookbehind for & (HTML entities like &#8987;)
    # Use word boundary or end-of-token to avoid matching #dba-alerts
    hex_pattern = re.compile(r'(?<!&)#([0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})(?![0-9a-fA-F\w-])')

    lines = content.splitlines()
    code_lines = _strip_comments(content)
    for i, line in enumerate(lines, 1):
        # Skip lines with exempt marker (bare or reasoned)
        if _is_exempt(line):
            continue

        # Scan the comment-stripped code (// and /* */ blanked) so hex-shaped
        # tokens inside comments — e.g. issue refs like (PR #153) — are ignored.
        code_part = code_lines[i - 1]

        # Find hex patterns
        for m in hex_pattern.finditer(code_part):
            hex_val = "#" + m.group(1)

            # Exceptions: #fff, #000, #ffffff, #000000
            if hex_val.lower() in ("#fff", "#000", "#ffffff", "#000000"):
                continue

            issues.append({
                "line": i,
                "hex": hex_val,
                "context": line.strip()[:80],
            })

    return issues


def check_hardcoded_px_values(content: str, filename: str) -> List[Dict]:
    """Scan for hardcoded px values in style objects.

    Looks for patterns like: fontSize: '14px', padding: '12px', etc.
    Skips: 0px, 1px, 2px (borders/hairlines), className strings.

    Returns list of {line_num, px, context}.
    """
    issues = []

    lines = content.splitlines()
    code_lines = _strip_comments(content)
    for i, line in enumerate(lines, 1):
        # Skip lines with exempt marker (bare or reasoned)
        if _is_exempt(line):
            continue

        # Comment-stripped code (// and /* */ blanked) for this line.
        code_part = code_lines[i - 1]

        # Only check inside style object context (rough heuristic)
        # Look for style={ or style=` patterns
        if "style=" not in code_part and "style =" not in code_part:
            continue

        # Find style property patterns
        # Match patterns like: fontSize: '14px', padding: 12, margin: "8px"
        # Group 3 captures the trailing unit (if any) so percentage/viewport/
        # em values are NOT misread as px. A bare number (no unit) is treated
        # as px because React maps unitless numeric style values to px.
        prop_pattern = re.compile(
            r'(\w+)\s*:\s*[\'"]?(\d+)(px|%|vh|vw|em|rem|fr|s|ms)?[\'"]?'
        )

        for m in prop_pattern.finditer(code_part):
            prop_name = m.group(1)
            px_value = m.group(2)
            unit = m.group(3)

            # Only px (or unitless → React defaults to px) is a violation.
            # %, vh/vw, em/rem, fr, s/ms are legitimately not px (e.g.
            # width: '100%' must not be flagged as 100px).
            if unit not in (None, "px"):
                continue

            # Exceptions: 0, 1, 2 (borders/hairlines)
            if int(px_value) in (0, 1, 2):
                continue

            issues.append({
                "line": i,
                "px": f"{px_value}px",
                "property": prop_name,
                "context": line.strip()[:80],
            })

    return issues


# Saturated semantic STROKE tokens used as a TEXT color. --da-color-error
# (#ef4444 = 3.76:1) and --da-color-warning (#f59e0b = 2.15:1) are below the
# WCAG 1.4.3 AA floor (4.5:1) as text on the light-theme page background; the
# design system ships AA-verified `-text` variants (#991b1b / #92400e) for
# exactly this. Only error/warning are flagged: --da-color-info (#2563eb ~5.2:1)
# and -success (#047857 ~5.5:1) already pass as text on white; their `-text`
# variants (for text on the `-soft` backgrounds) are optional, not required.
# The trailing `\)` anchors the BARE token, so `-error-text` / `-error-soft` are
# not matched; the `text-\[` prefix means border-/bg- usages are never flagged
# (saturated is correct for strokes/borders). This is the #885/#904 class.
_SATURATED_TEXT_RE = re.compile(r"text-\[color:var\(--da-color-(error|warning)\)\]")

# (c2) inline / style-object FOREGROUND form — the className regex's blind spot.
# _SATURATED_TEXT_RE only sees the Tailwind `text-[…]` utility; it never catches
# the SAME saturated token fed to a foreground COLOR via an inline style or a
# colors-map literal — e.g. `color: 'var(--da-color-error)'`, or a `text:` map
# entry (the TIER_COLORS / GROUP_COLORS convention) later applied as
# `color: colors.text`. Same WCAG 1.4.3 failure on a light / `-soft` background,
# same fix (`-text` variant), so it feeds the SAME token_issues stream.
#
# TERNARY / CONDITIONAL coverage (the widening — #1074 blind spot). The prior form
# required a quote IMMEDIATELY after `color:`, so it caught only the literal
# `color: 'var(--da-color-error)'` and MISSED the token when it sits inside a
# conditional VALUE, e.g.
#     color: isOutlier ? 'var(--da-color-error)' : 'var(--da-color-tag-fg)'
#     color: over ? 'var(--da-color-error)' : near ? 'var(--da-color-warning)' : '…success'
# The value scan now matches a bare `var(--da-color-(error|warning))` appearing
# ANYWHERE in the foreground property's value — including any branch of a
# ternary/conditional. NOTE (out of scope, tracked in #1075): variable / prop
# INDIRECTION such as `const c = cond ? … ; …; color: c` stays uncaught — this is a
# deliberately line-based regex lint, NOT an AST analysis.
#
# VALUE-BOUNDING (critical false-positive guard, trap 1). The scanned value is
# bounded to the foreground property itself via the `[^,;}\n]` char class: the scan
# stops at the first `,` / `;` / `}` / newline that separates one property from the
# next. So a saturated token on a SIBLING non-foreground property on the SAME line —
# `{ color: 'var(--da-color-tag-fg)', background: 'var(--da-color-error)' }` — is NOT
# mis-attributed to `color:` (the `background` token lives past the comma). A ternary
# value has no top-level comma, so it stays wholly within bounds.
#
# Foreground-key ALLOW-LIST (conservative — NOT "any key"): color / text / textColor.
#   - color     — the canonical CSS/React inline foreground-color property.
#   - text      — the established colors-map foreground key (TIER_COLORS/GROUP_COLORS),
#                 applied downstream as `color: colors.text`.
#   - textColor — common camelCase alias for the same foreground slot.
# DELIBERATELY EXCLUDED because a saturated hue there is CORRECT (a stroke / paint /
# background is not body text on a light bg): background / backgroundColor / bg /
# border / borderColor / stroke, AND `fill`. `fill` is an SVG paint used mostly for
# decorative shapes / status marks where the vivid hue is intended; line-by-line we
# cannot tell an SVG <text> fill from a shape fill, so flagging it would false-
# positive on every status dot / chart mark — it stays out. Key match is case-
# sensitive and prefixed by `(?<![\w-])`, so the `color`/`text` alternatives cannot
# begin mid-identifier: `backgroundColor:` / `borderColor:` (capital C) AND the
# hyphenated CSS forms `background-color:` / `border-color:` / `--brand-color:` (the
# `color` there is preceded by `-`) all fail to match — bare OR inside a ternary.
#
# Anchoring / no-double-flag guards:
#   - trailing `\)` binds the BARE token so `-error-text` / `-error-soft` never match;
#     a MIXED ternary `cond ? 'var(--da-color-error)' : 'var(--da-color-error-text)'`
#     still flags on its bare true-branch. error/warning only: info / success already
#     pass AA as text (their `-text` variants are optional).
#   - `(?<!color:)` before `var\(` is the SINGLE no-double-flag guard. It defers to
#     (c1) any `var(` that is glued directly to `color:` — which is exactly the
#     `text-[color:var(--da-color-error)]` Tailwind shape, whether it appears as a raw
#     className OR as a colors-MAP entry whose value is a class STRING
#     (`text: 'text-[color:var(--da-color-error)]'` / `color: 'text-[…] bg-…'`,
#     config-lint SEVERITY_COLORS / summary chips). A genuine inline/ternary value's
#     `var(` is preceded by a quote or space (not `color:`), so it is unaffected.
#     (A front `(?!var\()` was tried but is fully redundant: `\s*` backtracks the space
#     into the value scan, so this lookbehind alone already dedups every className form
#     — mutation-tested, its removal breaks no test.)
_SATURATED_INLINE_TEXT_RE = re.compile(
    r"""(?<![\w-])(?:color|text|textColor)\s*:\s*[^,;}\n]*?(?<!color:)var\(--da-color-(error|warning)\)"""
)


def check_saturated_token_as_text(content: str, filename: str) -> List[Dict]:
    """Scan for a saturated error/warning token used as a FOREGROUND text color.

    Two forms, one WCAG 1.4.3 failure, one fix (the AA-verified ``-text`` variant),
    reported into a single stream:

    (c1) Tailwind className ``text-[color:var(--da-color-error)]`` / ``…-warning)]``.
    (c2) inline style / colors-map foreground literal — a bare
         ``var(--da-color-(error|warning))`` appearing ANYWHERE in the value of a
         foreground key (``color:`` / ``text:`` / ``textColor:``), e.g.
         ``color: 'var(--da-color-error)'``, the ``text:`` entry of a
         TIER_COLORS/GROUP_COLORS map later applied as ``color: c.text``, OR a
         ternary/conditional branch such as
         ``color: isOutlier ? 'var(--da-color-error)' : 'var(--da-color-tag-fg)'``.
         The value is bounded to the property itself (scan stops at the next
         ``,``/``;``/``}``/newline) so a saturated token on a SIBLING non-foreground
         property on the same line is not mis-attributed.

    NOT flagged (a saturated hue is correct there): ``border``/``borderColor``,
    ``background``/``backgroundColor``/``bg``, ``stroke``, ``fill`` (SVG paint), the
    ``-soft`` background and ``-error-text``/``-warning-text`` variants (the fix, even
    as a ternary branch); and the (c1) className is never double-counted by (c2) —
    both the raw ``text-[color:var(…)]`` utility and a colors-map value that is itself
    a class STRING (``text: 'text-[color:var(…)]'``) stay counted once by (c1).
    Variable/prop indirection (``color: c``) is out of scope (#1075) — this is a
    line-based regex lint, not an AST analysis. Honors the same
    ``/* token-exempt */`` marker and comment-stripping as the other checks; only
    error/warning are in scope (info/success already pass AA as text; their
    ``-text`` variants are optional).

    Returns list of {line, token, suggestion, context}.
    """
    issues = []
    lines = content.splitlines()
    code_lines = _strip_comments(content)
    for i, line in enumerate(lines, 1):
        if _is_exempt(line):
            continue
        # Scan comment-stripped code so the bad pattern inside a doc comment
        # (e.g. this very docstring quoted elsewhere) is not flagged. Both the
        # className (c1) and inline/foreground (c2) forms feed one stream.
        code_part = code_lines[i - 1]
        for pattern in (_SATURATED_TEXT_RE, _SATURATED_INLINE_TEXT_RE):
            for m in pattern.finditer(code_part):
                token = m.group(1)  # 'error' | 'warning'
                issues.append({
                    "line": i,
                    "token": f"--da-color-{token}",
                    "suggestion": f"--da-color-{token}-text",
                    "context": line.strip()[:80],
                })
    return issues


# (d) Raw Tailwind palette classes (dev-rules S1, ADR-013). A raw palette
# utility (`text-gray-600`, `bg-red-50`, `text-white`) is hardcoded and does
# NOT flip under `[data-theme="dark"]`; the `--da-color-*` tokens do. The class
# definition lives in _lib_palette (shared with scan_component_health.py), and
# this rule is a ratchet over PER-FILE COUNTS, not a diff-only line check
# (plus, in diff mode, the baseline vs. the diff base's baseline):
#   - count > baseline                 -> fail (new palette classes)
#   - count < baseline                 -> fail (run --update-baseline, so the
#                                         lower number becomes the new ceiling)
#   - baseline names a missing file    -> fail (prune it)
#   - file not in baseline, count > 0  -> fail (new file with palette classes)
# A line carrying `palette-ok: <reason>` is not counted.


def scan_palette_counts(root: Path | None = None) -> Dict[str, List[Tuple[int, str]]]:
    """Return {repo-relative posix path: [(line, class), ...]} for every
    scanned file under ``root`` (default PORTAL_SRC), including files with
    zero palette classes. One TypeScript run covers every file; raises
    CommentScanUnavailable when it cannot run."""
    root = PORTAL_SRC if root is None else root
    sources: Dict[str, str] = {}
    for path in iter_palette_files(root):
        try:
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        try:
            rel = path.relative_to(REPO_ROOT).as_posix()
        except ValueError:
            rel = path.as_posix()
        sources[rel] = content
    return find_palette_classes_many(sources)


class BaselineError(Exception):
    """The baseline file is missing or malformed (here or at the diff base)."""


def parse_palette_baseline(raw: str, where: str) -> Dict[str, int]:
    """Parse baseline text; raise BaselineError naming ``where``."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise BaselineError(f"palette baseline is not valid JSON: {where}: {e}") from e
    if not isinstance(data, dict) or not all(
        isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)
        for k, v in data.items()
    ):
        raise BaselineError(
            f"palette baseline must be an object of {{path: int}}: {where}"
        )
    return data


def load_palette_baseline(path: Path | None = None) -> Dict[str, int]:
    """Read the per-file baseline; raise BaselineError if unusable."""
    path = PALETTE_BASELINE if path is None else path
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as e:
        raise BaselineError(
            f"palette baseline not found: {path} "
            f"(create it with --update-baseline)"
        ) from e
    return parse_palette_baseline(raw, str(path))


def _git(args: List[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, encoding="utf-8",
        errors="replace", cwd=str(REPO_ROOT), timeout=30,
    )


def load_base_palette_baseline(base: str) -> Dict[str, int] | None:
    """The baseline as committed at the diff base ``base``.

    None when the file does not exist at the base: the change that
    introduces it sets the first ceiling, so there is nothing to compare
    with (treating it as an empty ceiling would fail every entry of the
    introducing change itself). A base that is not a commit, or a file
    there that cannot be read or parsed, raises BaselineError (exit 2).
    """
    spec = f"{base}:{PALETTE_BASELINE_REL}"
    if _git(["cat-file", "-e", spec]).returncode != 0:
        if _git(["rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"]).returncode != 0:
            raise BaselineError(f"diff base {base!r} is not a commit; cannot read "
                                f"{PALETTE_BASELINE_REL} there")
        return None
    shown = _git(["show", spec])
    if shown.returncode != 0:
        raise BaselineError(f"cannot read {spec}: {shown.stderr.strip()}")
    return parse_palette_baseline(shown.stdout, spec)


def compare_with_base_baseline(
    baseline: Dict[str, int], base_baseline: Dict[str, int]
) -> List[Dict]:
    """The baseline itself may only go down relative to the diff base.

    Returns findings {path, kind, count, baseline} with kind "raised" (an
    entry above its value at the base) or "added" (an entry > 0 for a path
    the base does not list). ``--update-baseline`` cannot launder an
    increase: the base's file is the ceiling, and a deliberate palette class
    is waived per line with ``palette-ok: <reason>``, which is not counted.
    """
    findings: List[Dict] = []
    for path, n in baseline.items():
        if path in base_baseline:
            if n > base_baseline[path]:
                findings.append({"path": path, "kind": "raised", "count": n,
                                 "baseline": base_baseline[path], "occurrences": []})
        elif n > 0:
            findings.append({"path": path, "kind": "added", "count": n,
                             "baseline": 0, "occurrences": []})
    findings.sort(key=lambda f: f["path"])
    return findings


_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def added_lines_by_file(base: str) -> Dict[str, set]:
    """{repo-relative path: {line numbers added since ``base``}} for the
    portal source tree, from ONE ``git diff -M`` (rename detection: a moved
    file whose content did not change has no added lines). The diff is of
    the working tree against ``base``. Raises BaselineError if git fails."""
    try:
        rel_src = PORTAL_SRC.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        rel_src = str(PORTAL_SRC)
    proc = _git(["-c", "core.quotePath=false", "diff", "-M", "--unified=0", "--no-color",
                 "--no-ext-diff", base, "--", rel_src])
    if proc.returncode != 0:
        raise BaselineError(f"git diff -M {base} failed: {proc.stderr.strip()}")
    out: Dict[str, set] = {}
    current = None
    for line in proc.stdout.splitlines():
        if line.startswith("+++ "):
            target = line[4:]
            current = None if target == "/dev/null" else target[2:] if target.startswith("b/") else target
            if current is not None:
                out.setdefault(current, set())
            continue
        m = _HUNK_RE.match(line)
        if m and current is not None:
            start = int(m.group(1))
            count = 1 if m.group(2) is None else int(m.group(2))
            out[current].update(range(start, start + count))
    return out


def split_unexplained_rises(
    base_findings: List[Dict], counts: Dict[str, List[Tuple[int, str]]],
    added: Dict[str, set],
) -> Tuple[List[Dict], List[Dict]]:
    """Split raised / added findings into (blocking, notes).

    A rise is blocking only when the diff ADDED lines to that file that carry
    a palette class. With none — a moved or renamed file (``git diff -M``
    sees no added line), or a change in what counts (the source did not
    change) — it is a note: the number moved, nothing new was written.
    Laundering a new class through --update-baseline still blocks: the new
    class sits on an added line.
    """
    blocking: List[Dict] = []
    notes: List[Dict] = []
    for f in base_findings:
        new_lines = added.get(f["path"], set())
        if any(ln in new_lines for ln, _ in counts.get(f["path"], [])):
            blocking.append(f)
        else:
            notes.append(f)
    return blocking, notes


def render_palette_baseline(counts: Dict[str, List[Tuple[int, str]]]) -> str:
    """Serialize the baseline: files with a non-zero count, sorted keys."""
    data = {k: len(v) for k, v in sorted(counts.items()) if v}
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def compare_palette_baseline(
    counts: Dict[str, List[Tuple[int, str]]], baseline: Dict[str, int]
) -> List[Dict]:
    """Return ratchet findings, sorted by path.

    Each finding is {path, kind, count, baseline, occurrences} with kind one
    of "increased", "stale" (count dropped, or a zero entry), "gone"
    (baseline names a file that no longer exists) and "new" (a file with
    palette classes that the baseline does not list).
    """
    findings: List[Dict] = []
    for path, base in baseline.items():
        if path not in counts:
            findings.append({"path": path, "kind": "gone", "count": 0,
                             "baseline": base, "occurrences": []})
            continue
        occ = counts[path]
        n = len(occ)
        if n > base:
            kind = "increased"
        elif n < base or base == 0:
            kind = "stale"
        else:
            continue
        findings.append({"path": path, "kind": kind, "count": n,
                         "baseline": base, "occurrences": occ})
    for path, occ in counts.items():
        if path not in baseline and occ:
            findings.append({"path": path, "kind": "new", "count": len(occ),
                             "baseline": 0, "occurrences": occ})
    findings.sort(key=lambda f: f["path"])
    return findings


def _iter_rule_files() -> List[Path]:
    files: List[Path] = []
    for scan_dir in (JSX_TOOLS_DIR, WIZARD_DIR):
        if not scan_dir.is_dir():
            continue
        files.extend(
            p for p in scan_dir.rglob("*")
            if p.is_file() and p.suffix in SCAN_SUFFIXES
        )
    return sorted(set(files))


def scan_jsx_files(diff_base: str | None = None) -> Tuple[Dict[str, List[Dict]], Dict[str, List[Dict]], Dict[str, List[Dict]]]:
    """Scan portal .jsx / .js files for rules (a)(b)(c).

    If ``diff_base`` is None: full-scan every file under JSX_TOOLS_DIR +
    WIZARD_DIR. If ``diff_base`` is a ref: only flag findings on lines ADDED
    in the current diff vs that base. Rule (d) is not here: it always scans
    the whole tree (see scan_palette_counts / compare_palette_baseline).

    Returns (hex_issues, px_issues, token_issues) by file.
    """
    hex_issues = defaultdict(list)
    px_issues = defaultdict(list)
    token_issues = defaultdict(list)

    for jsx_file in _iter_rule_files():
        try:
            content = jsx_file.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue

        rel_path = str(jsx_file.relative_to(REPO_ROOT))

        hex_found = check_hardcoded_hex_colors(content, jsx_file.name)
        px_found = check_hardcoded_px_values(content, jsx_file.name)
        token_found = check_saturated_token_as_text(content, jsx_file.name)

        # If diff-only, filter findings to lines actually added in current diff
        if diff_base is not None:
            try:
                added_lines = {ln for ln, _ in get_diff_added_lines(jsx_file, diff_base)}
            except subprocess.CalledProcessError:
                # Git error — keep all findings (safer than silent suppress)
                added_lines = None
            if added_lines is not None:
                hex_found = [h for h in hex_found if h["line"] in added_lines]
                px_found = [h for h in px_found if h["line"] in added_lines]
                token_found = [h for h in token_found if h["line"] in added_lines]

        if hex_found:
            hex_issues[rel_path] = hex_found
        if px_found:
            px_issues[rel_path] = px_found
        if token_found:
            token_issues[rel_path] = token_found

    return dict(hex_issues), dict(px_issues), dict(token_issues)


def _read_pr_body(pr_body_file: str | None) -> str | None:
    """Read PR body from --pr-body-file or $PR_BODY env var."""
    if pr_body_file:
        try:
            return Path(pr_body_file).read_text(encoding="utf-8")
        except (FileNotFoundError, PermissionError) as e:
            print(f"WARN: cannot read --pr-body-file {pr_body_file}: {e}", file=sys.stderr)
    return os.environ.get("PR_BODY") or None


# ---------------------------------------------------------------------------
# Main check logic
# ---------------------------------------------------------------------------

_PALETTE_KIND_TEXT = {
    "increased": "palette count rose {baseline} -> {count} (+{delta}); new raw "
                 "Tailwind palette classes are blocked — use a --da-color-* token",
    "stale": "palette count dropped {baseline} -> {count} but the baseline was "
             "not updated — run --update-baseline and commit it",
    "gone": "file no longer exists but the baseline still lists it "
            "({baseline}) — run --update-baseline and commit it",
    "new": "file is not in the baseline and has {count} raw Tailwind palette "
           "class(es) — use --da-color-* tokens",
    "raised": "baseline entry rose {baseline} -> {count} (+{delta}) against the "
              "diff base — the baseline may only go down; use a --da-color-* "
              "token, or `palette-ok: <reason>` on a deliberate line",
    "added": "baseline gained an entry ({count}) the diff base does not have — "
             "new palette classes are blocked even through --update-baseline; "
             "use --da-color-* tokens, or `palette-ok: <reason>` per line",
}
_MAX_OCCURRENCES_SHOWN = 20


def order_occurrences(occ: List[Tuple[int, str]], added_lines) -> List[Tuple[int, str, bool]]:
    """Occurrences on lines added in the diff first (flagged True), the rest
    after, each group in line order. ``added_lines`` None = unknown."""
    added = set(added_lines or ())
    fresh = [(ln, c, True) for ln, c in occ if ln in added]
    old = [(ln, c, False) for ln, c in occ if ln not in added]
    return fresh + old


def _added_lines_for(path: str, diff_base: str | None):
    if diff_base is None:
        return None
    try:
        return {ln for ln, _ in get_diff_added_lines(REPO_ROOT / path, diff_base)}
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return None


def _print_palette_findings(findings: List[Dict], diff_base: str | None = None) -> None:
    for f in findings:
        delta = f["count"] - f["baseline"]
        print(f"[{f['path']}]")
        print("  (d) " + _PALETTE_KIND_TEXT[f["kind"]].format(
            baseline=f["baseline"], count=f["count"], delta=delta))
        if f["kind"] in ("increased", "new"):
            occ = order_occurrences(f["occurrences"], _added_lines_for(f["path"], diff_base))
            for line, cls, fresh in occ[:_MAX_OCCURRENCES_SHOWN]:
                mark = "  (added in this diff)" if fresh else ""
                print(f"    L{line}: {cls}{mark}")
            if len(occ) > _MAX_OCCURRENCES_SHOWN:
                print(f"    ... {len(occ) - _MAX_OCCURRENCES_SHOWN} more")
        print()


def main():
    """Run all design token usage checks."""
    parser = argparse.ArgumentParser(
        description="JSX 設計 token 使用完整性 lint"
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="CI 模式: 有違規時 exit 1"
    )
    parser.add_argument(
        "--full-scan", action="store_true",
        help="Rules (a)(b)(c): scan ALL existing violations (default: diff-only — "
             "only added lines). Rule (d) always counts every file; with "
             "--full-scan it is not compared with the diff base's baseline.",
    )
    parser.add_argument(
        "--diff-base", default=None,
        help="Override diff base (default: $LINT_DIFF_BASE / $GITHUB_BASE_REF / origin/main).",
    )
    parser.add_argument(
        "--pr-body-file", default=None,
        help="Path to file containing PR body for bypass tag check "
             "(rules (a)(b)(c) only; rule (d) cannot be bypassed).",
    )
    parser.add_argument(
        "--update-baseline", action="store_true",
        help="Rewrite tools/portal/palette-baseline.json from the current "
             "per-file palette counts, then exit (rules (a)(b)(c) are not run). "
             "An entry raised above the diff base's still fails the next run.",
    )
    args = parser.parse_args()

    try:
        palette_counts = scan_palette_counts()
    except CommentScanUnavailable as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    if args.update_baseline:
        text = render_palette_baseline(palette_counts)
        PALETTE_BASELINE.write_text(text, encoding="utf-8", newline="\n")
        total = sum(len(v) for v in palette_counts.values())
        files = sum(1 for v in palette_counts.values() if v)
        print(f"Wrote {PALETTE_BASELINE_REL}: "
              f"{total} palette class(es) in {files} file(s).")
        sys.exit(EXIT_OK)

    try:
        baseline = load_palette_baseline()
    except BaselineError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # Resolve scan mode for rules (a)(b)(c); the same base is the ceiling
    # for rule (d)'s baseline.
    base_baseline = None
    if args.full_scan:
        scan_mode = "full-scan"
        diff_base = None
    else:
        try:
            diff_base, base_label = resolve_diff_base_labeled(args.diff_base)
        except DiffBaseMissingError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)
        scan_mode = f"diff vs {base_label}"
        try:
            base_baseline = load_base_palette_baseline(diff_base)
        except BaselineError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)

    hex_issues, px_issues, token_issues = scan_jsx_files(diff_base=diff_base)
    palette_findings = compare_palette_baseline(palette_counts, baseline)
    palette_notes: List[Dict] = []
    if base_baseline is not None:
        rises = compare_with_base_baseline(baseline, base_baseline)
        if rises:
            try:
                added = added_lines_by_file(diff_base)
            except BaselineError as e:
                print(f"ERROR: {e}", file=sys.stderr)
                sys.exit(EXIT_CALLER_ERROR)
            blocking, palette_notes = split_unexplained_rises(rises, palette_counts, added)
            palette_findings += blocking
    for n in palette_notes:
        what = ("raised {baseline} -> {count}" if n["kind"] == "raised"
                else "new entry {count}").format(**n)
        print(f"note: [{n['path']}] {what} without palette on added lines: "
              f"counting change or move (allowed)")
    palette_total = sum(len(v) for v in palette_counts.values())

    all_files = set(hex_issues.keys()) | set(px_issues.keys()) | set(token_issues.keys())
    abc_violations = 0

    if not all_files and not palette_findings:
        print(f"✓ 設計 token 使用檢查通過 (mode={scan_mode}; palette "
              f"{palette_total} == baseline)。")
        sys.exit(EXIT_OK)

    # Print results grouped by file
    for filename in sorted(all_files):
        print(f"[{filename}]")

        # Hex color violations
        if filename in hex_issues:
            for issue in hex_issues[filename]:
                print(f"  L{issue['line']}: hardcoded hex {issue['hex']} "
                      f"(use --da-color-* token)")
                abc_violations += 1

        # PX value violations
        if filename in px_issues:
            for issue in px_issues[filename]:
                print(f"  L{issue['line']}: hardcoded px '{issue['px']}' "
                      f"in {issue['property']} (use --da-space-* or --da-font-size-*)")
                abc_violations += 1

        # Saturated stroke token used as a text color (WCAG 1.4.3, #885/#904)
        if filename in token_issues:
            for issue in token_issues[filename]:
                print(f"  L{issue['line']}: saturated var({issue['token']}) used as text color "
                      f"— fails WCAG AA contrast in light theme; use var({issue['suggestion']})")
                abc_violations += 1

        print()

    # Rule (d): per-file palette ratchet (always a full count)
    _print_palette_findings(palette_findings, diff_base)
    total_violations = abc_violations + len(palette_findings)

    # Summary
    print(f"TOTAL: {total_violations} violation(s) in "
          f"{len(all_files | {f['path'] for f in palette_findings})} file(s) "
          f"(mode={scan_mode}; palette ratchet: full count, {palette_total} counted)")

    # Bypass check (lint-policy.md §4) — rules (a)(b)(c) only.
    pr_body = _read_pr_body(args.pr_body_file)
    bypass_reason = parse_bypass_tag(pr_body, "design-token-usage")
    if bypass_reason:
        print(
            f"\n⚠️  BYPASSED via PR body: {bypass_reason}\n"
            f"   {abc_violations} (a)(b)(c) finding(s) above are author-acknowledged.\n"
            f"   Reviewer must confirm bypass is justified."
        )
        if not palette_findings:
            sys.exit(EXIT_OK)
        print(
            f"\n✗ The bypass does not cover rule (d) ({len(palette_findings)} palette "
            f"finding(s)).\n"
            "   The palette baseline is a ratchet checked on every run, not on\n"
            "   the diff: a bypassed increase would merge and then fail every\n"
            "   later run on main. Mark a deliberate class with\n"
            "   `palette-ok: <reason>` on its line instead."
        )

    # Exit with appropriate code
    if args.ci and total_violations > 0:
        print(
            "\nFix: replace hardcoded values with --da-* tokens; for a saturated\n"
            "  error/warning token used as text, switch to its -text variant\n"
            "  (--da-color-error-text / --da-color-warning-text). OR add\n"
            "  /* token-exempt */ on the line if intentional (e.g. on a dark bg).\n"
            "Palette ratchet (d): replace raw Tailwind palette classes (any\n"
            "  default color family, plus white / black) with --da-color-*\n"
            "  tokens; mark a deliberate one with `palette-ok: <reason>` in a\n"
            "  comment on the same line; after removing some, run\n"
            "    python3 scripts/tools/lint/check_design_token_usage.py --update-baseline\n"
            "  and commit tools/portal/palette-baseline.json.\n"
            "Or, for (a)(b)(c) only, add to PR description (per lint-policy.md §4):\n"
            "  bypass-lint: design-token-usage\n"
            "  reason: <≥30 words explaining why this is legitimate>",
        )
        sys.exit(EXIT_VIOLATION)
    sys.exit(EXIT_OK)


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
