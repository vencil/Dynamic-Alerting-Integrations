#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
generate_alert_reference.py - Auto-generate ALERT-REFERENCE.md from Rule Pack YAML files.

Scans all Rule Pack YAML files (rule-pack-*.yaml), extracts alert rules, and generates
both Chinese and English ALERT-REFERENCE documents grouped by Rule Pack.

Usage:
    python3 generate_alert_reference.py [--dry-run] [--check] [--output-dir DIR]

Flags:
    --dry-run       Print to stdout instead of writing to file
    --check         Compare generated vs existing, exit 1 if different (CI drift detection)
    --output-dir    Directory to write output files (default: ./rule-packs)

SAST Rules:
    - File operations use absolute paths
    - Rule packs are read by Prometheus' rule loader (da-read prometheus-rules)
    - No shell execution
"""

import json
import os
import sys
import difflib
import functools
from pathlib import Path
from typing import Dict, List, Tuple, Any

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)  # Docker flat layout
sys.path.insert(0, os.path.join(_THIS_DIR, ".."))  # Repo subdir layout
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_paths import classify_path  # noqa: E402  (#3276)
from _lib_io import (  # noqa: E402  (#3981: the two references are repo artifacts)
    exit_on_output_write_error, write_repo_artifacts)
import _lib_consumer_read  # noqa: E402  (#3206: rule files as Prometheus reads them)
import _lib_pack_catalog  # noqa: E402  (each pack's display label)
sys.path.insert(0, os.path.join(_THIS_DIR, "..", "lint"))
# The metadata annotation templates (#3483): shown as the bare label name, so a
# summary reads `[tier] {{ $labels.tenant }}: …` — nothing that could pass for a
# valid Go template (or an HTML tag in the rendered Markdown table).
from check_metadata_annotations import METADATA_ANNOTATIONS  # noqa: E402
from _lib_versions import read_platform_version  # noqa: E402  (#4251: frontmatter version)
sys.path.insert(0, os.path.join(_THIS_DIR, "..", "ops"))
# The registry's projection (#3833): which real exporter a pack was checked
# against, and the start-up flags its alerts need.
from _rule_packs_generated import THRESHOLD_PACKS  # noqa: E402
from _registry_lib import start_flags  # noqa: E402


def _apart_from_server(entry: dict) -> str:
    """What an `exporters:` entry's note says besides the server: equal for
    entries that differ only in the server and the states captured from it,
    in whatever order the registry writes their keys."""
    rest = {k: v for k, v in entry.items() if k not in ("server", "states", "identity")}
    return json.dumps(rest, sort_keys=True)


def exporter_note(pack_name: str, lang: str) -> List[str]:
    """The lines under a pack's heading that name the exporter version its
    alerts were checked against and the non-default flags they need (#3833,
    `packs.<pack>.exporters` of rule-packs/threshold-registry.yaml). Empty for
    a pack without `exporters:`. Entries that differ only in the server the
    exporter was pointed at (#5164) are one line that names every server."""
    lines = []
    servers: Dict[str, List[str]] = {}
    entries = (THRESHOLD_PACKS.get(pack_name) or {}).get("exporters") or []
    for e in entries:
        if e.get("server"):
            servers.setdefault(_apart_from_server(e), []).append(f"{e['server']['image']} {e['server']['tag']}")
    for e in {_apart_from_server(e): e for e in entries}.values():
        sep = "、" if lang == "zh" else ", "
        against = sep.join(servers.get(_apart_from_server(e), []))
        # One span, in order: `--` and what follows it are positional.
        zh, en = start_flags(e, "<伺服器位址>"), start_flags(e, "<server address>")
        flags = (f"`{' '.join(zh)}`" if zh else "") if lang == "zh" else (f"`{' '.join(en)}`" if en else "")
        if lang == "zh":
            # with jars: the tag is the JDK's; the library's version is in the jar list
            what = (f"`{e['name']}`（跑在 {e['image']} {e['tag']} 上）" if e.get("jars")
                    else f"`{e['name']}` {e['tag']}")
            text = f"> 本 pack 的告警以 {what} 的實際輸出核對過{f'（對象：{against}）' if against else ''}。"
            if flags:
                text += f"exporter（沒有獨立 exporter 時是伺服器本身）要依序帶上這些啟動參數，否則有告警沒有資料：{flags}。"
        else:
            what = (f"`{e['name']}` (on {e['image']} {e['tag']})" if e.get("jars")
                    else f"`{e['name']}` {e['tag']}")
            text = f"> This pack's alerts were checked against what {what} serves{f' for {against}' if against else ''}."
            if flags:
                text += (" Start the exporter (the server itself, where there is no separate exporter) "
                         f"with these arguments, in this order, or some alerts have no data: {flags}.")
        config = " ".join(f"`{c}`" for c in e.get("config") or [])
        if config:
            text += (f"伺服器設定檔要有這些行，否則有告警沒有資料：{config}。" if lang == "zh" else
                     f" The server's configuration file must hold these lines, or some alerts have no data: {config}.")
        jars = " ".join(f"`{j['coordinates']}`" for j in e.get("jars") or [])
        if jars:
            text += (f"指標由應用程式內的函式庫輸出，核對時 classpath 上是：{jars}。" if lang == "zh" else
                     f" The metrics come from libraries inside the application; the check ran with: {jars}.")
        lines += [text, ""]
    return lines


def readable(text: str) -> str:
    """*text* with every canonical metadata query template shortened to its label name."""
    for label, tpl in METADATA_ANNOTATIONS.items():
        text = text.replace(tpl, label)
    return text

# Built-in mapping for recommended actions by alert pattern
RECOMMENDED_ACTIONS = {
    # Down/Absent patterns
    "Down": {
        "zh": "立即檢查伺服器狀態、網路連線；查看系統日誌",
        "en": "Immediately check server status and network connectivity; review system logs",
    },
    "Absent": {
        "zh": "確認相關元件已啟動、配置正確；檢查元件日誌",
        "en": "Verify component is running and configured correctly; check component logs",
    },
    # Connection patterns
    "HighConnections": {
        "zh": "檢查連線池配置、應用連線是否有洩漏；考慮增加最大連線數",
        "en": "Check connection pool configuration and potential leaks; consider increasing max connections",
    },
    "HighConnectionsCritical": {
        "zh": "立即介入，檢查活躍連線、殺掉閒置連線；考慮應用端限流",
        "en": "Immediate intervention required; check active connections, kill idle sessions; consider app-level throttling",
    },
    # Memory patterns
    "HighMemory": {
        "zh": "檢查資源消耗、優化配置；考慮增加記憶體或啟用壓縮",
        "en": "Check resource consumption and optimize configuration; consider increasing memory or enabling compression",
    },
    # Replication patterns
    "HighReplicationLag": {
        "zh": "檢查複寫狀態、網路連線；檢查複寫隊列堆積情況",
        "en": "Check replication status and network connectivity; inspect queue buildup",
    },
    "HighReplicationLagCritical": {
        "zh": "立即檢查副本健康狀態；考慮手動追趕或重新同步",
        "en": "Immediately check replica health; consider manual catch-up or resync",
    },
    # Query/Performance patterns
    "HighSlowQueries": {
        "zh": "檢查慢查詢日誌，找出優化候選；考慮調整相關參數",
        "en": "Check slow query logs, identify optimization candidates; consider parameter tuning",
    },
    "HighDeadlocks": {
        "zh": "分析死鎖查詢日誌、調整應用邏輯減少衝突；考慮增加鎖定超時時間",
        "en": "Analyze deadlock query logs, adjust application logic to reduce contention; consider increasing lock timeout",
    },
    # Unconfigured threshold (#1200 D-A A3)
    "ThresholdNotConfigured": {
        "zh": "在租戶設定寫入該 key 的門檻值即可啟用，根層不必先宣告（#4163）。不需要這條告警就寫 \"disable\"，提醒隨之結束",
        "en": "Write a threshold for the key in the tenant config to arm it; the root need not declare it first (#4163). Write \"disable\" if the alert is not wanted, which also ends the notice",
    },
    # Oracle PGA_AGGREGATE_LIMIT unset (#4044): a configuration notice, not a fault
    "PGALimitNotSet": {
        "zh": "替 instance 標籤指出的資料庫設定 PGA_AGGREGATE_LIMIT，PGA 比例就會開始計算；不需要 PGA 告警就把 oracle_pga_usage_percent 寫成 \"disable\"，提醒隨之結束",
        "en": "Set PGA_AGGREGATE_LIMIT on the database the instance label names, and its PGA share is computed again; write \"disable\" for oracle_pga_usage_percent if the PGA alert is not wanted, which also ends the notice",
    },
    # Containers no memory alert covers (#5137): a configuration notice, not a fault
    "MemoryLimitMissing": {
        "zh": "替列出的容器設定 resources.limits.memory，記憶體告警就會涵蓋它們；不想收這則提醒就把 _state_unset_thresholds 設為 disable，ThresholdNotConfigured 的提醒會一併停掉",
        "en": "Set resources.limits.memory on the listed containers and the memory alerts cover them; set _state_unset_thresholds to disable if the notice is not wanted, which also ends the ThresholdNotConfigured notices",
    },
    # RabbitMQ resource alarms (#3973): publishers are blocked
    "MemoryAlarm": {
        "zh": "釋放記憶體（消化佇列、增加 consumer）或調高 vm_memory_high_watermark；watermark 為 0 時本來就會擋住所有 publisher",
        "en": "Free memory (drain queues, add consumers) or raise vm_memory_high_watermark; a watermark of 0 blocks publishers by design",
    },
    "DiskAlarm": {
        "zh": "釋放該節點的磁碟空間（清除或搬移資料、擴充磁碟）；調低 disk_free_limit 只會縮小磁碟寫滿前的安全邊際",
        "en": "Free disk space on the node (purge or move data, grow the volume); lowering disk_free_limit only narrows the margin before the disk fills",
    },
    # Default fallback
    "default": {
        "zh": "檢查告警指標、查看相關日誌；如需協助請聯絡平台團隊",
        "en": "Check alert metrics and review related logs; contact platform team for assistance if needed",
    },
}


def get_rule_pack_name(yaml_file: str) -> str:
    """Extract rule pack name from filename (e.g., rule-pack-mariadb.yaml -> mariadb),
    by the one declaration (#3471: `RULE_PACKS.member`); a name it does not
    declare keeps its stem."""
    member = _lib_consumer_read.RULE_PACKS.member(yaml_file)
    return member if member is not None else Path(yaml_file).stem


@functools.lru_cache(maxsize=1)
def _pack_catalog() -> dict:
    """rule-packs/pack-catalog.yaml, read once per run (both languages'
    headings come from it)."""
    return _lib_pack_catalog.load_pack_catalog()


def packs_in_catalog_order(packs) -> list:
    """*packs* in rule-packs/pack-catalog.yaml's order (the order every
    surface lists packs in); a pack the catalog lacks comes last, sorted,
    for `pack_heading` to refuse."""
    catalog = _pack_catalog()["packs"]
    return ([p for p in catalog if p in packs]
            + sorted(p for p in packs if p not in catalog))


def pack_heading(rule_pack: str) -> str:
    """The section heading of *rule_pack*: its rule-packs/pack-catalog.yaml
    label (the one display name every surface shares) + " Rule Pack".
    A pack the catalog lacks is refused (ValueError), never shown by id."""
    entry = _pack_catalog()["packs"].get(rule_pack)
    if entry is None:
        raise ValueError(f"rule pack {rule_pack!r} is not in rule-packs/pack-catalog.yaml")
    return f"{entry['label']} Rule Pack"


def extract_alerts(yaml_content: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Extract alert rules from parsed YAML content."""
    alerts = []

    if "groups" not in yaml_content:
        return alerts

    for group in yaml_content["groups"]:
        if "rules" not in group:
            continue

        for rule in group["rules"]:
            # Skip recording rules, only process alert rules
            if "alert" not in rule:
                continue

            alert_name = rule["alert"]
            severity = rule.get("labels", {}).get("severity", "unknown")
            # #3309: the one written maintenance decision; absent on platform
            # self-monitoring alerts (no tenant to put in maintenance).
            maintenance = rule.get("labels", {}).get("maintenance", "")
            # As Prometheus' rule loader prints it; absent = fires at once.
            for_ = str(rule.get("for") or "0s")
            annotations = rule.get("annotations", {})

            # Extract description from annotations
            summary = readable(annotations.get("summary", ""))
            description = readable(annotations.get("description", ""))

            # Use platform_summary if available (for dual-perspective alerts)
            platform_summary = readable(annotations.get("platform_summary", ""))
            # the Chinese reference reads the _zh twins (#4570)
            description_zh = readable(annotations.get("description_zh", ""))
            platform_summary_zh = readable(annotations.get("platform_summary_zh", ""))

            # The related metric comes from the rule's PromQL `expr` (the real
            # series the alert evaluates), NOT the prose description.
            expr = rule.get("expr", "")

            alerts.append(
                {
                    "name": alert_name,
                    "severity": severity,
                    "maintenance": maintenance,
                    "for": for_,
                    "summary": summary,
                    "description": description,
                    "platform_summary": platform_summary,
                    "description_zh": description_zh,
                    "platform_summary_zh": platform_summary_zh,
                    "expr": expr,
                }
            )

    for alert, metric in zip(alerts, primary_metrics([a["expr"] for a in alerts])):
        alert["metric"] = metric
    return alerts


def get_recommended_action(alert_name: str) -> Dict[str, str]:
    """The recommended action for an alert: the LONGEST pattern that is a
    substring of its name, so a ``…Critical`` entry beats the warning entry
    it extends whatever the dict order; no pattern → ``default``."""
    hits = [p for p in RECOMMENDED_ACTIONS if p != "default" and p in alert_name]
    if not hits:
        return RECOMMENDED_ACTIONS["default"]
    return RECOMMENDED_ACTIONS[max(hits, key=len)]


def primary_metrics(exprs: List[str]) -> List[str]:
    """Per rule ``expr``, the primary metric / series name it evaluates: the
    first one Prometheus' parse tree reads (``_lib_consumer_read.
    promql_metric_names``, #4150) — a recording rule's name included, the
    series an operator can actually query. "" for an expression that reads
    none by name (``vector(1)``, ``{__name__=~"…"}``) or that the parser
    refuses (a rule file Prometheus loaded parses, so never in a shipped
    pack). ⛔ Read off the parse, never off the text: a list of function and
    keyword names to skip went stale with Prometheus (``holt_winters``)."""
    out = []
    for names in _lib_consumer_read.promql_metric_names([e or "vector(0)" for e in exprs]):
        out.append(names[0] if isinstance(names, list) and names else "")
    return out


def _escape_table_cell(text: str) -> str:
    """Escape a value for safe inclusion in a Markdown table cell.

    ``|`` delimits columns, so a literal pipe — e.g. from a Go template like
    ``{{ $value | printf "%.0f" }}`` in an alert's trigger text — would split
    the row into phantom columns and break rendering. Escape pipes and flatten
    any stray newline (incl. Windows ``\\r\\n`` / lone ``\\r``) so each alert
    stays on one table row.

    The pipe-escape is idempotent: an already-escaped ``\\|`` is collapsed
    before re-escaping so re-running the generator never produces ``\\\\|``
    (a literal backslash + column break, which re-breaks the table).
    """
    if not text:
        return ""
    flattened = (
        text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    )
    return flattened.replace("\\|", "|").replace("|", "\\|")


#: The table's trigger cell shows the text up to the first
#: TRIGGER_SENTENCE_BREAK, cut at TRIGGER_CONDITION_LIMIT characters.
TRIGGER_CONDITION_LIMIT = 100
TRIGGER_SENTENCE_BREAK = "—"


def _trigger_source(alert: Dict[str, Any], lang: str = "en") -> str:
    """The text the trigger cell is cut from: ``platform_summary`` when the
    alert has one (written to fit the cell), else ``description``. For
    ``zh`` the same field's ``_zh`` twin, falling back to the English text
    when the alert has none (#4570).

    Every key is a literal: a computed key (``alert.get(field)``) could name
    ``expr`` as far as the PromQL text-flow ratchet can tell, so it counts
    the result as PromQL text (tests/shared/test_promql_text_boundary.py)."""
    if alert.get("platform_summary"):
        text, text_zh = alert.get("platform_summary"), alert.get("platform_summary_zh")
    else:
        text, text_zh = alert.get("description"), alert.get("description_zh")
    text = text or ""
    if lang == "zh":
        return text_zh or text
    return text


def trigger_condition_text(alert: Dict[str, Any], lang: str = "en") -> str:
    """The trigger cell's text, before table escaping: the first sentence of
    the source, at most TRIGGER_CONDITION_LIMIT characters."""
    return _trigger_source(alert, lang).split(TRIGGER_SENTENCE_BREAK)[0][:TRIGGER_CONDITION_LIMIT]


def trigger_condition_cut(alert: Dict[str, Any], lang: str = "en") -> bool:
    """True when the cell cuts the first sentence off mid-text — an on-call
    reader then sees half a condition (#4533). The fix is a
    ``platform_summary`` (``platform_summary_zh``) that states the condition
    within the limit."""
    first = _trigger_source(alert, lang).split(TRIGGER_SENTENCE_BREAK)[0]
    return len(first) > TRIGGER_CONDITION_LIMIT


#: How the `maintenance` label reads in the table (#3309).
MAINTENANCE_CELL = {
    "zh": {"mute": "靜音", "page": "照常觸發"},
    "en": {"mute": "muted", "page": "fires"},
}


def generate_markdown_zh(alerts_by_pack: Dict[str, List[Dict]]) -> str:
    """Generate Chinese ALERT-REFERENCE.md."""
    lines = [
        "---",
        'title: "Rule Pack 告警參考指南 (Alert Reference Guide)"',
        "tags: [alerts, reference, rule-packs]",
        "audience: [tenant, sre]",
        f"version: {read_platform_version()}",
        "lang: zh",
        "---",
        "# Rule Pack 告警參考指南 (Alert Reference Guide)",
        "",
        "> **Language / 語言：** **中文 (Current)** | [English](./ALERT-REFERENCE.en.md)",
        "",
        "本文件為租戶提供各 Rule Pack 中所有告警的統一參考，包括告警含義、觸發條件和建議動作。",
        "",
        "**注意**: 本指南僅涵蓋**使用者導向的閾值告警** (threshold alerts)。Operational Rule Pack 的 sentinel 告警為平台內部控制機制，不需要租戶操作。",
        "",
        "「維護期間」一欄取自每條告警的 `maintenance` label：`靜音` 表示租戶開啟 `_state_maintenance`（含 `recurring:` 週期窗）時這條不觸發，`照常觸發` 表示維護期間仍會通知。`for` 欄是條件要持續多久才告警，取自規則檔；`0s` 表示立刻告警。",
        "",
        "---",
        "",
    ]

    for pack_name in packs_in_catalog_order(alerts_by_pack):
        alerts = alerts_by_pack[pack_name]

        lines.append(f"## {pack_heading(pack_name)}")
        lines.append("")
        lines += exporter_note(pack_name, "zh")
        lines.append(
            "| 告警名稱 | 嚴重度 | `for` | 維護期間 | 觸發條件 | 建議動作 | 相關指標 |"
        )
        lines.append("|---|---|---|---|---|---|---|")

        for alert in alerts:
            name = alert["name"]
            severity = alert["severity"]

            # Escape pipes/newlines so Go-template trigger text (e.g.
            # `{{ $value | printf ... }}`) doesn't break the table row.
            trigger_condition = _escape_table_cell(trigger_condition_text(alert, "zh"))

            recommended_action = get_recommended_action(name)["zh"]
            in_maintenance = MAINTENANCE_CELL["zh"].get(alert.get("maintenance", ""), "—")

            # Related metric: the primary series from the rule's PromQL expr
            # (computed in extract_alerts).
            metric = alert.get("metric", "")

            lines.append(
                f"| {name} | {severity} | {alert.get('for', '0s')} | {in_maintenance} | {trigger_condition} | {recommended_action} | {metric} |"
            )

        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)


def generate_markdown_en(alerts_by_pack: Dict[str, List[Dict]]) -> str:
    """Generate English ALERT-REFERENCE.en.md."""
    lines = [
        "---",
        'title: "Rule Pack Alert Reference Guide"',
        "tags: [alerts, reference, rule-packs]",
        "audience: [tenant, sre]",
        f"version: {read_platform_version()}",
        "lang: en",
        "---",
        "# Rule Pack Alert Reference Guide",
        "",
        "> **Language / 語言：** **English (Current)** | [中文](./ALERT-REFERENCE.md)",
        "",
        "This document provides tenants with a unified reference for all alerts across Rule Packs, including alert meanings, trigger conditions, and recommended actions.",
        "",
        "**Note**: This guide covers only **user-facing threshold alerts**. Sentinel alerts in the Operational Rule Pack are platform-internal control mechanisms and do not require tenant action.",
        "",
        "The *In maintenance* column is each alert's `maintenance` label: `muted` means the rule does not fire while the tenant has `_state_maintenance` on (a `recurring:` window included); `fires` means it still notifies during maintenance. The `for` column is how long the condition must hold before the alert fires, read from the rule file; `0s` fires at once.",
        "",
        "---",
        "",
    ]

    for pack_name in packs_in_catalog_order(alerts_by_pack):
        alerts = alerts_by_pack[pack_name]

        lines.append(f"## {pack_heading(pack_name)}")
        lines.append("")
        lines += exporter_note(pack_name, "en")
        lines.append("| Alert Name | Severity | `for` | In maintenance | Trigger Condition | Recommended Action | Related Metric |")
        lines.append("|---|---|---|---|---|---|---|")

        for alert in alerts:
            name = alert["name"]
            severity = alert["severity"]

            # Escape pipes/newlines so Go-template trigger text (e.g.
            # `{{ $value | printf ... }}`) doesn't break the table row.
            trigger_condition = _escape_table_cell(trigger_condition_text(alert))

            recommended_action = get_recommended_action(name)["en"]
            in_maintenance = MAINTENANCE_CELL["en"].get(alert.get("maintenance", ""), "—")

            # Related metric: the primary series from the rule's PromQL expr
            # (computed in extract_alerts).
            metric = alert.get("metric", "")

            lines.append(
                f"| {name} | {severity} | {alert.get('for', '0s')} | {in_maintenance} | {trigger_condition} | {recommended_action} | {metric} |"
            )

        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)


def load_rule_packs(rule_packs_dir: str) -> Dict[str, List[Dict]]:
    """Load and parse all rule pack YAML files, return alerts grouped by pack."""
    alerts_by_pack = {}

    # The rule packs are the one declaration's (#3471: `rule_pack_files`,
    # rule-pack-*.yaml|yml; an undeclared YAML beside them is named, not
    # passed over), read the way Prometheus' rule loader reads them (#3206,
    # ADR-203 §12: `da-read prometheus-rules`, one run for all). A pack the
    # loader refuses — or a missing da-read — stops the generator; it does
    # not document around it.
    try:
        # #1595 D1a: a tenant-facing reference — the declared platform packs
        # (`PLATFORM_PACKS`) are left out by the declaration, not by name.
        yaml_files = [f for f in _lib_consumer_read.tenant_rule_pack_files(rule_packs_dir)
                      if _lib_consumer_read.RULE_PACKS.member(f)
                      not in _lib_consumer_read.COMPILED_PACKS]
        rule_files = _lib_consumer_read.prometheus_rule_files(yaml_files)
    except _lib_consumer_read.ConsumerReadError as e:
        print(f"Error reading rule packs: {_lib_consumer_read.error_text(e)}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    for yaml_file, rule_file in zip(yaml_files, rule_files):
        pack_name = get_rule_pack_name(str(yaml_file))
        alerts = extract_alerts(rule_file.documents[0])
        if alerts:
            alerts_by_pack[pack_name] = alerts

    return alerts_by_pack


def _reference_paths(rule_packs_dir: str) -> Tuple[str, str]:
    """The two references this tool owns (Chinese, English), beside the
    rule packs they describe."""
    return (str(Path(rule_packs_dir) / "ALERT-REFERENCE.md"),
            str(Path(rule_packs_dir) / "ALERT-REFERENCE.en.md"))


@exit_on_output_write_error
def main():
    """CLI entry point: generate_alert_reference.py - Auto-generate ALERT-REFERENCE.md from Rule Pack YAML files."""
    parser = ToolArgumentParser(
        description="Auto-generate ALERT-REFERENCE.md from Rule Pack YAML files"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print to stdout instead of writing to file",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Compare generated vs existing, exit 1 if different (CI drift detection)",
    )
    parser.add_argument(
        "--output-dir",
        default="./rule-packs",
        help="Directory containing rule pack YAML files (default: ./rule-packs)",
    )

    args = parser.parse_args()

    # Resolve to absolute path
    rule_packs_dir = str(Path(args.output_dir).resolve())

    # #3276: the shared judgement of a caller-given path.
    problem = classify_path(rule_packs_dir, "dir", lang="en", flag="--output-dir")
    if problem is not None:
        print(f"Error: rule packs directory is not a directory: {problem.message}",
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # Load rule packs
    alerts_by_pack = load_rule_packs(rule_packs_dir)

    if not alerts_by_pack:
        print("Error: No alerts found in rule packs", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # Generate markdown. A pack the catalog does not name has no heading to
    # give it: a caller error, not a section titled by its file name.
    try:
        content_zh = generate_markdown_zh(alerts_by_pack)
        content_en = generate_markdown_en(alerts_by_pack)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    if args.dry_run:
        print("=== ALERT-REFERENCE.md (Chinese) ===")
        print(content_zh)
        print("\n\n=== ALERT-REFERENCE.en.md (English) ===")
        print(content_en)
        return

    # Define output paths
    file_zh, file_en = _reference_paths(rule_packs_dir)

    if args.check:
        # Check mode: compare generated vs existing
        differences = []

        # Check Chinese version
        if Path(file_zh).exists():
            with open(file_zh, "r", encoding="utf-8") as f:
                existing_zh = f.read()
            if existing_zh != content_zh:
                diff = list(
                    difflib.unified_diff(
                        existing_zh.splitlines(keepends=True),
                        content_zh.splitlines(keepends=True),
                        fromfile="existing ALERT-REFERENCE.md",
                        tofile="generated ALERT-REFERENCE.md",
                    )
                )
                differences.extend(diff)
        else:
            print(
                f"Warning: {file_zh} does not exist, skipping Chinese version check",
                file=sys.stderr,
            )

        # Check English version
        if Path(file_en).exists():
            with open(file_en, "r", encoding="utf-8") as f:
                existing_en = f.read()
            if existing_en != content_en:
                diff = list(
                    difflib.unified_diff(
                        existing_en.splitlines(keepends=True),
                        content_en.splitlines(keepends=True),
                        fromfile="existing ALERT-REFERENCE.en.md",
                        tofile="generated ALERT-REFERENCE.en.md",
                    )
                )
                differences.extend(diff)
        else:
            print(
                f"Warning: {file_en} does not exist, skipping English version check",
                file=sys.stderr,
            )

        if differences:
            print("ALERT-REFERENCE files are out of sync with rule packs:", file=sys.stderr)
            print("".join(differences), file=sys.stderr)
            sys.exit(EXIT_VIOLATION)
        else:
            print(
                "OK: ALERT-REFERENCE files are synchronized with rule packs",
                file=sys.stdout,
            )
            sys.exit(EXIT_OK)

    # Write mode. #3981: through the artifact entry — atomic, and a target
    # that is not a regular file is refused before it is opened (a FIFO there
    # used to hang this run). BOTH targets are judged before either is
    # written, so an English target of that kind does not leave the Chinese
    # file regenerated alone. #4250: so does one this process may not write
    # (a read-only file): the batch judges both writable before the first.
    # Only what the write alone meets (a full disk, a failing rename) can
    # still leave the first file updated, and the error names it. Both are
    # written every run, changed or not, as before. A failure is rc 2, named,
    # by `exit_on_output_write_error` on `main`.
    write_repo_artifacts([(file_zh, content_zh), (file_en, content_en)])
    print(f"Generated {file_zh}")
    print(f"Generated {file_en}")


if __name__ == "__main__":
    import _lib_exitcodes
    _lib_exitcodes.run(main)
