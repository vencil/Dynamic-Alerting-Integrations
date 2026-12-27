#!/usr/bin/env python3
"""generate_portal_reference.py — 互動工具總覽頁的工具表、Portal 術語表資料與 CLI 互動場命令目錄的產生器

Lint class & scope (lint-policy.md §3): drift-guard (map↔source)，每組各有一個來源：

  * 工具表：`docs/assets/tool-registry.yaml` → `docs/interactive-tools{,.en}.md`
    sentinel 之間的表格（依旅程階段分組；`internal` 階段是維護者自用，不列）。
  * 術語表：`docs/glossary{,.en}.md` 的字母段落 →
    `tools/portal/src/interactive/tools/_common/data/glossary.json`。
  * CLI 互動場：da-tools 的命令表與各工具的 argparse →
    `tools/portal/src/interactive/tools/cli-playground/commands.js` 的 `COMMANDS`
    （見 `_cli_catalog.py`）。

中文術語表每條定義的下一行是一段註解，只有 Portal 用得到，頁面上看不見：

    **Threshold（閾值）**
    :   觸發告警的數值界線…
        <!-- portal: core | related: Tenant, Three-State Config Logic | tool: threshold-calculator -->

  分類必填（見 CATEGORIES）；`related` 是其他條目的英文詞；`tool` 是工具的 key。
  英文版不重複這段註解，兩份以英文詞配對。

用法:
  python3 scripts/tools/dx/generate_portal_reference.py            # 就地寫入
  python3 scripts/tools/dx/generate_portal_reference.py --check    # CI 模式（drift → exit 1）
"""
import os
import re
import sys
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_THIS_DIR))
from _lib_output import (  # noqa: E402  (#2128, #3981, #4250)
    check_repo_artifact, exit_on_output_write_error, write_repo_artifacts)
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_VIOLATION  # noqa: E402
from _lib_exitcodes import ToolArgumentParser, encode_json  # noqa: E402  (#4056)

from _lib_yaml_strict import strict_safe_load  # noqa: E402

import _cli_catalog  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCS = REPO_ROOT / "docs"
REGISTRY = DOCS / "assets" / "tool-registry.yaml"
OVERVIEW = {"zh": DOCS / "interactive-tools.md", "en": DOCS / "interactive-tools.en.md"}
GLOSSARY = {"zh": DOCS / "glossary.md", "en": DOCS / "glossary.en.md"}
GLOSSARY_JSON = (REPO_ROOT / "tools" / "portal" / "src" / "interactive" / "tools"
                 / "_common" / "data" / "glossary.json")
CLI_COMMANDS_JS = (REPO_ROOT / "tools" / "portal" / "src" / "interactive" / "tools"
                   / "cli-playground" / "commands.js")
SITE = "https://vencil.github.io/Dynamic-Alerting-Integrations/"

TOOLS_START = "<!-- TOOLS_START -->"
TOOLS_END = "<!-- TOOLS_END -->"

#: Phase order and titles, as on the Hub (tools/portal/src/pages/hub-render.js).
PHASES = {
    "deploy": ("部署", "Deploy"),
    "configure": ("設定", "Configure"),
    "monitor": ("監控", "Monitor"),
    "troubleshoot": ("排錯", "Troubleshoot"),
    "reference": ("參考資料", "Reference"),
}
#: The maintainers' own tools; the Hub does not list them either.
INTERNAL_PHASE = "internal"

#: Glossary categories in display order.
CATEGORIES = {
    "core": ("核心概念", "Core"),
    "config": ("租戶設定", "Tenant config"),
    "rules": ("告警規則", "Rules"),
    "routing": ("通知與路由", "Routing"),
    "ops": ("維運", "Operations"),
    "onboarding": ("導入與遷移", "Onboarding"),
    "platform": ("元件與工具", "Components"),
    "k8s": ("Kubernetes", "Kubernetes"),
}

_TERM = re.compile(r"^\*\*(.+?)\*\*$")
_META = re.compile(r"^\s*<!-- portal: (.+?) -->$")
_LETTER = re.compile(r"^## [A-Z]$")
_LINK = re.compile(r"\]\((?!https?://)([^)#\s]+)(#[^)\s]*)?\)")


class SourceShapeError(ValueError):
    """A source is not in the shape this generator reads."""


# ── the overview page's tool tables ────────────────────────────────────────
def load_registry() -> dict:
    return strict_safe_load(REGISTRY.read_text(encoding="utf-8"))


def _audience(tool: dict, roles: list, lang: str) -> str:
    """The Hub roles that see *tool*; "everyone" when all of them do."""
    seen = [r["title"][lang] for r in roles if set(r["audience"]) & set(tool["audience"])]
    if len(seen) == len(roles):
        return "所有人" if lang == "zh" else "Everyone"
    return ("、" if lang == "zh" else ", ").join(seen)


def render_tool_tables(registry: dict, lang: str) -> str:
    """One table per phase, tools in registry order (ends with a newline)."""
    i = 0 if lang == "zh" else 1
    tools, roles = registry["tools"], registry["roles"]
    unknown = sorted({t["journey_phase"] for t in tools} - set(PHASES) - {INTERNAL_PHASE})
    if unknown:
        raise SourceShapeError(f"{REGISTRY.name}: journey_phase not in PHASES: {', '.join(unknown)}")
    head = "| 工具 | 給誰 | 做什麼 |" if lang == "zh" else "| Tool | For whom | What it does |"
    out = []
    for phase, titles in PHASES.items():
        rows = [t for t in tools if t["journey_phase"] == phase]
        if not rows:
            continue
        out += [f"### {titles[i]}", "", head, "|---|---|---|"]
        for t in rows:
            url = f"assets/jsx-loader.html?component={t['key']}&lang={lang}"
            desc = " ".join(t["desc"][lang].split()).replace("|", "\\|")
            out.append(f"| [{t['title'][lang]}]({url}) | {_audience(t, roles, lang)} | {desc} |")
        out.append("")
    return "\n".join(out)


def replace_block(content: str, block: str, doc: Path) -> str:
    """*content* with what is between the sentinels replaced by *block*."""
    if content.count(TOOLS_START) != 1 or content.count(TOOLS_END) != 1:
        raise SourceShapeError(f"{doc.name}: expected one {TOOLS_START} … {TOOLS_END} pair")
    before, rest = content.split(TOOLS_START)
    after = rest.split(TOOLS_END)[1]
    return f"{before}{TOOLS_START}\n{block}{TOOLS_END}{after}"


# ── the portal's glossary data ─────────────────────────────────────────────
def term_key(title: str) -> str:
    """`Tenant（租戶）` / `` `group_left` `` → `Tenant` / `group_left`."""
    return re.split(r"\s*[(（]", title, maxsplit=1)[0].strip("` ")


def _site_link(m: re.Match) -> str:
    """A link relative to docs/ as the full site URL: the portal also runs
    where the documentation site is not. `x.en.md` is served as `en/x/`."""
    path, anchor = m.group(1), m.group(2) or ""
    lang = ""
    if path.endswith(".en.md"):
        lang, path = "en/", path[:-len(".en.md")] + ".md"
    page = re.sub(r"(?:(?<=/)|^)README/$", "", re.sub(r"\.md$", "/", path))
    return f"]({SITE}{lang}{page}{anchor})"


def parse_glossary(text: str, name: str) -> dict:
    """{key: {title, def, meta}} from the letter sections, in page order."""
    terms: dict = {}
    lines = text.splitlines()
    in_terms = False
    for n, line in enumerate(lines):
        if line.startswith("## "):
            in_terms = bool(_LETTER.match(line))
            continue
        m = _TERM.match(line) if in_terms else None
        if not m:
            continue
        title, key = m.group(1).replace("`", ""), term_key(m.group(1))
        body = lines[n + 1] if n + 1 < len(lines) else ""
        if not body.startswith(":   "):
            raise SourceShapeError(f"{name}: {key}: the definition must be the next line, "
                                   "one line starting with ':   '")
        if key in terms:
            raise SourceShapeError(f"{name}: {key} is defined twice")
        meta = _META.match(lines[n + 2]) if n + 2 < len(lines) else None
        terms[key] = {"title": title, "def": _LINK.sub(_site_link, body[4:].strip()),
                      "meta": meta.group(1) if meta else None}
    if not terms:
        raise SourceShapeError(f"{name}: no terms found")
    return terms


def parse_meta(meta, key: str, keys: set, tools: set) -> dict:
    """`core | related: A, B | tool: x`, each part checked against its source."""
    if meta is None:
        raise SourceShapeError(f"glossary.md: {key}: no `<!-- portal: <category> … -->` line")
    category, *parts = [p.strip() for p in meta.split("|")]
    if category not in CATEGORIES:
        raise SourceShapeError(f"glossary.md: {key}: category {category!r} is not one of "
                               f"{', '.join(CATEGORIES)}")
    out = {"category": category, "related": []}
    for part in parts:
        name, _, value = part.partition(":")
        value = value.strip()
        if name == "related":
            out["related"] = [v.strip() for v in value.split(",")]
            unknown = [v for v in out["related"] if v not in keys]
            if unknown:
                raise SourceShapeError(f"glossary.md: {key}: related names no term: {', '.join(unknown)}")
        elif name == "tool":
            if value not in tools:
                raise SourceShapeError(f"glossary.md: {key}: tool {value!r} is not in {REGISTRY.name}")
            out["tool"] = value
        else:
            raise SourceShapeError(f"glossary.md: {key}: unknown part {part!r}")
    return out


def render_glossary(zh_text: str, en_text: str, registry: dict) -> str:
    zh = parse_glossary(zh_text, "glossary.md")
    en = parse_glossary(en_text, "glossary.en.md")
    if set(zh) != set(en):
        raise SourceShapeError("glossary.md and glossary.en.md define different terms: "
                               + ", ".join(sorted(set(zh) ^ set(en))))
    tools = {t["key"] for t in registry["tools"]}
    terms = []
    for key, z in zh.items():
        meta = parse_meta(z["meta"], key, set(zh), tools)
        terms.append({"term": key, "title": {"zh": z["title"], "en": en[key]["title"]},
                      **meta, "def": {"zh": z["def"], "en": en[key]["def"]}})
    order = list(CATEGORIES)
    terms.sort(key=lambda t: order.index(t["category"]))  # stable: page order within one
    doc = {
        "_generated": "GENERATED from docs/glossary.md and docs/glossary.en.md by "
                      "generate_portal_reference.py — DO NOT EDIT. Run `make portal-reference`.",
        "categories": {k: {"zh": v[0], "en": v[1]} for k, v in CATEGORIES.items()},
        "terms": terms,
    }
    return encode_json(doc) + "\n"


def render_all() -> list:
    """[(path, content), ...] of every artifact this tool writes."""
    registry = load_registry()
    out = [(path, replace_block(path.read_text(encoding="utf-8"),
                                render_tool_tables(registry, lang), path))
           for lang, path in OVERVIEW.items()]
    out.append((GLOSSARY_JSON, render_glossary(GLOSSARY["zh"].read_text(encoding="utf-8"),
                                               GLOSSARY["en"].read_text(encoding="utf-8"), registry)))
    out.append((CLI_COMMANDS_JS,
                _cli_catalog.replace_catalog(CLI_COMMANDS_JS.read_text(encoding="utf-8"))))
    return out


@exit_on_output_write_error
def main() -> int:
    parser = ToolArgumentParser(description="產生互動工具總覽頁的工具表、Portal 的術語表資料與 CLI 互動場的命令目錄")
    parser.add_argument("--check", action="store_true", help="CI 模式：有 drift 就 exit 1，不寫檔")
    args = parser.parse_args()
    try_utf8_stdout()

    try:
        for path in (*OVERVIEW.values(), GLOSSARY_JSON, CLI_COMMANDS_JS):
            check_repo_artifact(path)
        artifacts = render_all()
        # Bytes, not read_text(): that would normalize a CRLF copy away.
        stale = [(path, content) for path, content in artifacts
                 if not path.exists() or path.read_bytes() != content.encode("utf-8")]
    except (OSError, UnicodeDecodeError, SourceShapeError, _cli_catalog.CatalogError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_CALLER_ERROR

    if not args.check:
        write_repo_artifacts(stale)
    for path, _content in artifacts:
        rel = path.relative_to(REPO_ROOT).as_posix()
        if not any(path == p for p, _c in stale):
            print(f"✅ {rel} 是最新的。")
        elif args.check:
            print(f"❌ {rel} 已過期。請跑 `make portal-reference`。")
        else:
            print(f"✅ {rel}：已更新")
    return EXIT_VIOLATION if args.check and stale else 0


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
