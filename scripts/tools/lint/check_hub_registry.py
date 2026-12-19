#!/usr/bin/env python3
"""check_hub_registry.py — what the Hub reads from tool-registry.yaml is complete and public.

The Hub (docs/interactive/index.html) draws its role entries, its task
cards and every tool card from docs/assets/tool-registry.yaml (through the
build's dist/tool-registry.json). The page cannot tell a missing translation
or an unknown icon from a real value: it shows the English text in Chinese
mode, or a blank icon. This lint refuses those in the registry, where they
are written. Internal codes in the published text (a tag like ``PR-12``) are
the codename gates' (``check_codename_leak.py``, ``check_codename_gate.py``),
which read every field the build publishes of the registry (#4850): one set
of rules, not a second one here.

What it checks
--------------
1. Top-level keys are ``tools``, ``icons`` and ``roles``; a tool carries only
   the fields something reads (a dropped field such as ``hub_section`` does
   not come back unnoticed).
2. Every tool's ``title`` and ``desc`` have a non-empty ``en`` and ``zh``;
   ``tags`` is ``{en: [...], zh: [...]}`` with the same number of non-empty
   tags in each language.
3. Every tool's ``icon`` is a key of ``icons``, and every ``icons`` key has
   a ``.card-icon.<key>`` style in the Hub (the stylesheets it links from
   ``tools/portal/src/pages``, i.e. ``hub.css``; #4984).
4. ``journey_phase`` is one the Hub has a section for (``internal`` tools are
   kept out of the public Hub, so they need none).
5. ``roles``: each has ``role`` (not ``all``: ``?role=all`` is the Hub's
   "every tool" value), an ``icon`` (the glyph the getting-started wizard
   shows on the role's card: one short symbol, no letters or digits),
   ``title``/``desc`` in both languages, an ``audience`` and exactly three
   ``tasks``; each task names a public tool
   (not ``internal``) whose ``audience`` meets the role's, with a ``label``
   in both languages. A task the role cannot see is the bug this catches:
   the tenant entry once had no tenant tool for managing tenants.

Usage
-----
  python3 scripts/tools/lint/check_hub_registry.py

Exit codes:
  0 = clean
  1 = at least one violation
  2 = the registry or the Hub cannot be read
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_yaml_strict import strict_safe_load  # noqa: E402  (#4111: duplicate keys refused)
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_portal_pages import PortalPagesError, page_styles  # noqa: E402  (#4984)

REPO_ROOT = Path(__file__).resolve().parents[3]
REGISTRY = REPO_ROOT / "docs" / "assets" / "tool-registry.yaml"
HUB_HTML = REPO_ROOT / "docs" / "interactive" / "index.html"

TOP_LEVEL_KEYS = {"tools", "icons", "roles"}
# A tool's fields, each with a reader: the build (key, file, shell), the Hub
# and loader (title, desc, audience, icon, tags, journey_phase) and
# lint_tool_consistency.py (appears_in).
TOOL_FIELDS = {
    "key", "title", "file", "audience", "icon", "tags", "desc",
    "journey_phase", "appears_in", "shell",
}
PUBLIC_PHASES = ("deploy", "configure", "monitor", "troubleshoot", "reference")
INTERNAL_PHASE = "internal"
TASKS_PER_ROLE = 3
# ?role=all is the Hub's "every tool" (docs/interactive/index.html ALL_ROLES):
# a role so named could never be chosen by a link.
RESERVED_ROLE_NAMES = {"all"}
# A role's icon is a glyph (an emoji, with its variation selector), not a name.
ROLE_ICON_MAX_CHARS = 4
# A keycap emoji (1️⃣, #️⃣): a base of 0-9, # or *, an optional VS16, U+20E3.
# Its base is ASCII, so an icon that is exactly one keycap is a glyph, not a
# name; anything else with a letter or digit is a name.
_KEYCAP = re.compile("[0-9#*]\ufe0f?\u20e3")
LANGS = ("en", "zh")


def _bilingual(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(value.get(lang), str) and value[lang].strip() for lang in LANGS
    )


def _check_tool(tool: dict, icons: dict, issues: list[str]) -> None:
    key = tool.get("key", "<no-key>")
    where = f"tool '{key}'"
    extra = sorted(set(tool) - TOOL_FIELDS)
    if extra:
        issues.append(f"{where}: field(s) {', '.join(extra)} have no reader — remove them")
    for field in ("title", "desc"):
        if not _bilingual(tool.get(field)):
            issues.append(f"{where}: `{field}` needs a non-empty `en` and `zh`")

    tags = tool.get("tags")
    if not (isinstance(tags, dict) and set(tags) == set(LANGS)
            and all(isinstance(tags[lang], list) for lang in LANGS)):
        issues.append(f"{where}: `tags` must be {{en: [...], zh: [...]}}")
    else:
        if len(tags["en"]) != len(tags["zh"]):
            issues.append(
                f"{where}: `tags` has {len(tags['en'])} en and {len(tags['zh'])} zh — "
                f"translate each tag")
        for lang in LANGS:
            for tag in tags[lang]:
                if not isinstance(tag, str) or not tag.strip():
                    issues.append(f"{where}: an empty `tags.{lang}` entry")

    icon = tool.get("icon")
    if icon not in icons:
        issues.append(f"{where}: icon {icon!r} is not a key of `icons:`")

    phase = tool.get("journey_phase")
    if phase not in PUBLIC_PHASES and phase != INTERNAL_PHASE:
        issues.append(
            f"{where}: journey_phase {phase!r} is none of "
            f"{', '.join(PUBLIC_PHASES + (INTERNAL_PHASE,))}")


def _check_roles(roles: object, tools: dict[str, dict], issues: list[str]) -> None:
    if not isinstance(roles, list) or not roles:
        issues.append("`roles:` must be a non-empty list")
        return
    seen: set[str] = set()
    for i, role in enumerate(roles):
        name = role.get("role") if isinstance(role, dict) else None
        where = f"role '{name}'" if name else f"roles[{i}]"
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", name):
            issues.append(f"{where}: `role` must be a lowercase name (it goes in ?role=)")
            continue
        if name in RESERVED_ROLE_NAMES:
            issues.append(
                f"{where}: `role` {name!r} is reserved — ?role={name} is the Hub's "
                f"\"every tool\" view")
        if name in seen:
            issues.append(f"{where}: duplicate role")
        seen.add(name)
        icon = role.get("icon")
        if not (isinstance(icon, str) and icon.strip()
                and len(icon.strip()) <= ROLE_ICON_MAX_CHARS
                and (_KEYCAP.fullmatch(icon.strip())
                     or not re.search(r"[A-Za-z0-9]", icon))):
            issues.append(
                f"{where}: `icon` must be one short glyph (an emoji), not "
                f"{icon!r} — the getting-started wizard shows it on the role's card")
        for field in ("title", "desc"):
            if not _bilingual(role.get(field)):
                issues.append(f"{where}: `{field}` needs a non-empty `en` and `zh`")
        audience = role.get("audience")
        if not isinstance(audience, list) or not audience:
            issues.append(f"{where}: `audience` must be a non-empty list")
            audience = []
        tasks = role.get("tasks")
        if not isinstance(tasks, list) or len(tasks) != TASKS_PER_ROLE:
            issues.append(f"{where}: needs exactly {TASKS_PER_ROLE} `tasks`")
            tasks = tasks if isinstance(tasks, list) else []
        task_tools: set[str] = set()
        for task in tasks:
            key = task.get("tool") if isinstance(task, dict) else None
            tool = tools.get(key)
            if tool is None:
                issues.append(f"{where}: task tool {key!r} is not a registry tool")
                continue
            if key in task_tools:
                issues.append(f"{where}: task tool {key!r} listed twice")
            task_tools.add(key)
            if tool.get("journey_phase") == INTERNAL_PHASE:
                issues.append(f"{where}: task tool {key!r} is internal, not on the public Hub")
            if not set(tool.get("audience") or []) & set(audience):
                issues.append(
                    f"{where}: task tool {key!r} has audience "
                    f"{tool.get('audience')} — none of the role's {audience}")
            if not _bilingual(task.get("label")):
                issues.append(f"{where}: task {key!r} `label` needs a non-empty `en` and `zh`")


def check(registry: dict, hub_html: str) -> list[str]:
    """Return the violations (empty when clean)."""
    issues: list[str] = []
    if not isinstance(registry, dict):
        return ["the registry must be a mapping"]
    extra = sorted(set(registry) - TOP_LEVEL_KEYS)
    if extra:
        issues.append(f"top-level key(s) {', '.join(extra)} have no reader — remove them")

    icons = registry.get("icons")
    if not isinstance(icons, dict) or not icons:
        issues.append("`icons:` must map each icon name to the glyph the Hub shows")
        icons = {}
    for name, glyph in icons.items():
        if not isinstance(glyph, str) or not glyph.strip():
            issues.append(f"icon {name!r} has no glyph")
        if not re.search(rf"\.card-icon\.{re.escape(str(name))}\b", hub_html):
            issues.append(f"icon {name!r} has no `.card-icon.{name}` style in the Hub")

    tools = registry.get("tools") or []
    if not isinstance(tools, list):
        # A mapping here would iterate its keys as strings and check nothing.
        issues.append(f"`tools:` must be a list, not {type(tools).__name__}")
        tools = []
    by_key: dict[str, dict] = {}
    for tool in tools:
        if isinstance(tool, dict):
            _check_tool(tool, icons, issues)
            by_key[tool.get("key")] = tool
    for phase in PUBLIC_PHASES:
        if f'id="{phase}-cards"' not in hub_html:
            issues.append(f"the Hub has no section for journey_phase {phase!r} (id=\"{phase}-cards\")")

    _check_roles(registry.get("roles"), by_key, issues)
    return issues


def main() -> int:
    parser = ToolArgumentParser(
        description=(
            "Check what the Hub reads from docs/assets/tool-registry.yaml: "
            "en/zh titles, descriptions and tags, known icons, and three public tasks and a glyph icon per role entry "
            "(no role named all)."
        ),
    )
    parser.parse_args()

    for path in (REGISTRY, HUB_HTML):
        if not path.is_file():
            print(f"ERROR: {path.relative_to(REPO_ROOT)} not found", file=sys.stderr)
            return EXIT_CALLER_ERROR
    with REGISTRY.open(encoding="utf-8") as f:
        registry = strict_safe_load(f)
    try:
        # The Hub's styles are in the stylesheets it links (hub.css), not in
        # its markup: read both, so `.card-icon.<key>` is found where it is.
        hub = HUB_HTML.read_text(encoding="utf-8") + "".join(
            "\n" + s.read_text(encoding="utf-8") for s in page_styles(HUB_HTML, REPO_ROOT))
    except PortalPagesError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_CALLER_ERROR
    issues = check(registry, hub)

    if not issues:
        print("OK: tool-registry.yaml gives the Hub complete, public entries.")
        return EXIT_OK
    print(f"FAIL: {len(issues)} Hub registry violation(s) in docs/assets/tool-registry.yaml:")
    for issue in issues:
        print(f"  - {issue}")
    print(
        "\nFix: give each text an en and a zh, use an icon listed under `icons:` (and style it in the Hub), and point each "
        "role's three tasks at public tools that role's audience can see; give "
        "each role a glyph `icon:` and a name other than `all`."
    )
    return EXIT_VIOLATION


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
