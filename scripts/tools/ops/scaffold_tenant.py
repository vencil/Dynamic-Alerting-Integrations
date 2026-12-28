#!/usr/bin/env python3
"""
scaffold_tenant.py — Interactive tenant config generator for Dynamic Alerting.

Generates:
  1. <tenant>.yaml         — Tenant threshold overrides (conf.d/ format)
  2. _defaults.yaml        — Platform defaults (optional, if starting fresh)
  3. scaffold-report.txt   — Summary with rule pack & Helm deployment instructions

Usage:
  python3 scripts/tools/ops/scaffold_tenant.py
  python3 scripts/tools/ops/scaffold_tenant.py --tenant db-c --db mariadb,redis -o output/
  python3 scripts/tools/ops/scaffold_tenant.py --non-interactive --tenant db-c --db mariadb
  python3 scripts/tools/ops/scaffold_tenant.py --tenant db-c --db mariadb --namespaces ns1,ns2,ns3
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import yaml

_THIS_DIR = Path(__file__).resolve().parent

# `try_utf8_stdout`: on a legacy Windows cp950/cp936 console, emoji print as
# themselves; without it they degrade to backslash escapes (importing
# _lib_compat already sets errors="backslashreplace", so not a crash) (#489).
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_i18n import lookup  # noqa: E402  (the one text-table lookup)
sys.path.insert(0, str(_THIS_DIR))  # Docker flat layout
sys.path.insert(0, str(_THIS_DIR.parent))  # Repo subdir layout
from _lib_constants import DOCS_INSTALL_URL, DOCS_SITE_BASE  # noqa: E402
from _lib_io import ensure_dir_or_die, write_operator_output_or_die  # noqa: E402
from _lib_i18n import detect_cli_lang  # noqa: E402
from _lib_validation import output_dir_type  # noqa: E402
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
import _lib_input  # noqa: E402  (#3445: --from-onboard is read by the lib)
from _lib_prompt import prompt_line  # noqa: E402  (#3822: an unreadable stdin is rc 2, named)
import _lib_prompt  # noqa: E402  (the multi-pick question)
from _lib_validation import is_valid_tenant_id, tenant_id_rule  # noqa: E402  (ADR-202)
import _lib_confedit  # noqa: E402  (ADR-203 §2: the conf.d files go to da-guard write)
import _lib_write_check  # noqa: E402  (the draft conf.d's name and layout check, #4014)
import _lib_metric_sources  # noqa: E402  (the shared tenant scrape job's name and the standard tail, #4890)

# #1641: every path this tool writes descends from -o/--output-dir, so every
# writer names that flag; an unusable path is rc=2 + one line, not a
# traceback at rc=1 (which reads as "invalid input").
_OUTPUT_FLAG = "-o/--output-dir"
from _registry_lib import (  # noqa: E402
    counterexample_sentence,
    shipped_dimensions_for_packs,
)
from _registry_lib import counterexample_for_key as _registry_counterexample_for_key  # noqa: E402

# Language detection for bilingual help
_LANG = detect_cli_lang()


# #3822: what an interactive run that cannot read stdin is told to do instead.
_NO_PROMPT_REMEDY = {
    'zh': '不經提示執行：--non-interactive --tenant <name> --db <type>[,<type>...]'
          '，或 --from-onboard <file>。',
    'en': 'To run without prompts: --non-interactive --tenant <name> '
          '--db <type>[,<type>...], or --from-onboard <file>.',
}


def _lang() -> str:
    """The language the operator is spoken to in, read at call time (a test
    pins it by setting `_LANG`)."""
    return 'zh' if _LANG == 'zh' else 'en'


def _ask(prompt: str) -> str:
    """One interactive answer (#3822): `prompt_line`, naming --non-interactive."""
    lang = _lang()
    return prompt_line(prompt, remedy=_NO_PROMPT_REMEDY[lang], lang=lang)


#: Every line this tool prints to the operator — prompts, progress, errors —
#: in both languages (`_t` reads it by `DA_LANG`). ⛔ What it WRITES
#: (`scaffold-report.txt`, the conf.d headers) is not here and does not follow
#: the locale: an artifact is the same bytes whoever runs the tool, the way
#: `da-tools init`'s generated files are (GitOps reproducibility).
_TEXT = {
    # ── interactive: the run ──
    'banner': {
        'zh': '  scaffold_tenant.py — 互動式 Tenant Config 產生器',
        'en': '  scaffold_tenant.py — Interactive Tenant Config Generator',
    },
    'ask_tenant': {
        'zh': '\n📛 Tenant namespace (例如 db-c): ',
        'en': '\n📛 Tenant namespace (e.g. db-c): ',
    },
    'tenant_empty': {
        'zh': '錯誤: Tenant name 不可為空',
        'en': 'ERROR: the tenant name must not be empty',
    },
    'db_question': {
        'zh': '📦 選擇要監控的 DB 類型:',
        'en': '📦 Select the DB types to monitor:',
    },
    'db_hint': {
        'zh': "  輸入數字或名稱 (逗號分隔，例如 1,3)，或 'all' 全選:",
        'en': "  Enter numbers or names (comma-separated, e.g. 1,3), or 'all' for every one:",
    },
    'db_ask': {'zh': '選擇: ', 'en': 'Choose: '},
    'selected': {'zh': '\n已選擇: {dbs}', 'en': '\nSelected: {dbs}'},
    'ask_customize': {
        'zh': '\n🔧 自訂閾值? (y=逐項設定 / N=使用預設值): ',
        'en': '\n🔧 Customize thresholds? (y = one by one / N = use the defaults): ',
    },
    'ask_namespaces': {
        'zh': '\n📍 K8s 命名空間 (逗號分隔，例如 ns1,ns2,ns3，空白跳過): ',
        'en': '\n📍 K8s namespaces (comma-separated, e.g. ns1,ns2,ns3; empty to skip): ',
    },
    'ask_profile': {
        'zh': '\n🏷️  使用 Tenant Profile? (輸入 profile 名稱，空白跳過): ',
        'en': '\n🏷️  Use a tenant profile? (its name; empty to skip): ',
    },
    'generating': {'zh': '\n⚙️  正在生成...', 'en': '\n⚙️  Generating...'},
    'writing_to': {'zh': '\n📁 輸出至 {dir}/', 'en': '\n📁 Writing to {dir}/'},
    'done': {'zh': '✅ Tenant config 生成完畢！', 'en': '✅ Tenant config generated!'},
    'preloaded': {
        'zh': '\n  所有核心 Rule Packs (包含自我監控) 已透過 Projected Volume 預載於平台，無需額外掛載。',
        'en': '\n  Every core Rule Pack (self-monitoring included) is preloaded on the platform '
              'through a Projected Volume; nothing more to mount.',
    },
    'see_report': {'zh': '\n詳見 {path}', 'en': '\nSee {path}'},
    # ── interactive: one threshold ──
    'value_platform': {
        'zh': '  {metric} [{desc}] (平台值 {value} {unit}；留空沿用平台值): ',
        'en': '  {metric} [{desc}] (platform value {value} {unit}; empty keeps it): ',
    },
    'value_reference': {
        'zh': '  {metric} [{desc}] (無平台值，參考值 {value} {unit}；須依自身 baseline 校準，留空跳過): ',
        'en': '  {metric} [{desc}] (no platform value; reference {value} {unit}, calibrate it '
              'to your own baseline; empty skips): ',
    },
    # ── interactive: the tenant's own settings ──
    'ask_maintenance': {
        'zh': '\n  啟用維護模式? (y/N): ',
        'en': '\n  Enable maintenance mode? (y/N): ',
    },
    'ask_expires': {
        'zh': '  設定到期時間 (ISO 8601, 如 2026-04-01T00:00:00Z, 空白=無期限): ',
        'en': '  Expiry (ISO 8601, e.g. 2026-04-01T00:00:00Z; empty = no expiry): ',
    },
    'ask_reason': {'zh': '  原因 (選填): ', 'en': '  Reason (optional): '},
    'silent_menu': {
        'zh': '\n  靜音模式 (Silent Mode):\n'
              '    1. Normal — 不靜音 (預設)\n'
              '    2. Warning — 只靜音 warning 通知\n'
              '    3. Critical — 只靜音 critical 通知\n'
              '    4. All — 靜音所有通知',
        'en': '\n  Silent mode:\n'
              '    1. Normal — nothing silenced (default)\n'
              '    2. Warning — silence warning notifications only\n'
              '    3. Critical — silence critical notifications only\n'
              '    4. All — silence every notification',
    },
    'ask_silent': {'zh': '  選擇 [1-4] (預設 1): ', 'en': '  Choose [1-4] (default 1): '},
    'dedup_menu': {
        'zh': '\n  嚴重度去重 (Severity Dedup):\n'
              '    1. Enable — critical 觸發時壓制 warning 通知 (預設)\n'
              '    2. Disable — warning 和 critical 通知都發送',
        'en': '\n  Severity dedup:\n'
              '    1. Enable — suppress the warning notification when critical fires (default)\n'
              '    2. Disable — send both the warning and the critical notification',
    },
    'ask_dedup': {'zh': '  選擇 [1-2] (預設 1): ', 'en': '  Choose [1-2] (default 1): '},
    'routing_menu': {
        'zh': '\n  告警路由 (Alert Routing):\n'
              '    設定通知目的地，空白跳過使用平台預設\n'
              '    支援類型: webhook | email | slack | teams | rocketchat | pagerduty',
        'en': '\n  Alert routing:\n'
              '    Set the notification destination; empty skips it and keeps the platform default\n'
              '    Types: webhook | email | slack | teams | rocketchat | pagerduty',
    },
    'ask_receiver_type': {
        'zh': '  Receiver type (預設 webhook): ',
        'en': '  Receiver type (default webhook): ',
    },
    'ask_email_to': {'zh': '  Email to (逗號分隔): ', 'en': '  Email to (comma-separated): '},
    'ask_smarthost': {
        'zh': '  SMTP smarthost (例如 smtp.example.com:587): ',
        'en': '  SMTP smarthost (e.g. smtp.example.com:587): ',
    },
    'ask_channel': {
        'zh': '  Channel (例如 #alerts，選填): ',
        'en': '  Channel (e.g. #alerts, optional): ',
    },
    'unknown_receiver': {
        'zh': "  WARN: 未知的類型 '{kind}'，略過告警路由",
        'en': "  WARN: unknown type '{kind}', skipping routing",
    },
    'ask_group_by': {
        'zh': '  Group by labels (逗號分隔，預設 alertname,tenant): ',
        'en': '  Group by labels (comma-separated, default alertname,tenant): ',
    },
    'ask_group_wait': {
        'zh': '  Group wait (預設 30s，範圍 5s-5m): ',
        'en': '  Group wait (default 30s, range 5s-5m): ',
    },
    'ask_group_interval': {
        'zh': '  Group interval (預設 5m，範圍 5s-5m): ',
        'en': '  Group interval (default 5m, range 5s-5m): ',
    },
    'ask_repeat_interval': {
        'zh': '  Repeat interval (預設 4h，範圍 1m-72h): ',
        'en': '  Repeat interval (default 4h, range 1m-72h): ',
    },
    # ── --catalog ──
    'catalog_preloaded': {'zh': '[預載]', 'en': '[preloaded]'},
    # ── non-interactive ──
    'need_tenant_and_db': {
        'zh': '錯誤: --non-interactive 模式需要 --tenant 和 --db 參數',
        'en': 'ERROR: --non-interactive needs both --tenant and --db',
    },
    'unsupported_db': {
        'zh': "錯誤: 不支援的 DB 類型 '{db}'",
        'en': "ERROR: unsupported DB type '{db}'",
    },
    'supported_dbs': {'zh': '支援的類型: {dbs}', 'en': 'Supported types: {dbs}'},
    'generating_tenant': {
        'zh': '⚙️  生成 {tenant} config (DBs: {dbs})...',
        'en': '⚙️  Generating the {tenant} config (DBs: {dbs})...',
    },
    'topology_needs_namespaces': {
        'zh': '  WARN: --topology=N:1 需要 --namespaces',
        'en': '  WARN: --topology=N:1 requires --namespaces',
    },
    'done_non_interactive': {
        'zh': '\n✅ 完成 (所有核心 Rule Packs (包含自我監控) 已透過 Projected Volume 預載於平台，無需額外掛載)',
        'en': '\n✅ Done (every core Rule Pack, self-monitoring included, is preloaded on the '
              'platform through a Projected Volume; nothing more to mount)',
    },
    # ── --from-onboard ──
    'onboard_no_tenants': {
        'zh': 'onboard hints 裡沒有任何租戶。',
        'en': 'No tenants found in onboard hints.',
    },
    'onboard_start': {
        'zh': '依 onboard hints 產生 {n} 個租戶...',
        'en': 'Auto-scaffolding {n} tenant(s) from onboard hints...',
    },
    'onboard_done': {
        'zh': '\n  已產生 {n} 個租戶至 {dir}/',
        'en': '\n  Scaffolded {n} tenants to {dir}/',
    },
    # ── refusals (rc 2) ──
    'invalid_tenant_id': {
        'zh': '錯誤: 不合法的 tenant id {tenant}（{rule}）',
        'en': 'ERROR: invalid tenant id {tenant} ({rule})',
    },
    'nothing_written': {
        'zh': '{what} — 未寫入任何檔案',
        'en': '{what} — nothing was written',
    },
    'cannot_judge_tree': {
        'zh': '無法透過 `da-guard parse-tree` 判讀 {out}（ADR-203 §2）：{exc}；未寫入任何檔案',
        'en': 'cannot judge {out} through `da-guard parse-tree` (ADR-203 §2): {exc}; '
              'nothing was written',
    },
    'cannot_judge_names': {
        'zh': '無法透過 `da-guard parse-tree` 判讀輸出檔名：{exc}；未寫入任何檔案',
        'en': 'cannot judge the output names through `da-guard parse-tree`: {exc}; '
              'nothing was written',
    },
    'read_as_config': {
        'zh': '{names} 會被當成 conf.d 設定讀取，卻不經 `da-guard write` 寫出（#3671）'
              '——未寫入任何檔案',
        'en': '{names} would be read as conf.d config but is not written through '
              '`da-guard write` (#3671) — nothing was written',
    },
}


def _t(key: str, **fields: object) -> str:
    """Text *key* of `_TEXT` in the operator's language, its fields filled."""
    text = lookup(_TEXT, key, _lang())
    return text.format(**fields) if fields else text

#: `--silent-mode` choices: the silencing targets plus the documented off word.
#: The exporter also takes the other off aliases (disabled / off / false);
#: tests/ops/test_scaffold_tenant.py keeps these within the tenant schema's
#: silentMode enum, which is pinned to the exporter's words (#3227).
SILENT_MODE_CHOICES = ("warning", "critical", "all", "disable")
#: The interactive menu's silent-mode picks (menu number -> target); each is
#: written as the scalar value or as the structured form's `target`.
INTERACTIVE_SILENT_TARGETS = {"2": "warning", "3": "critical", "4": "all"}

# Bilingual help strings
_HELP = {
    'description': {
        'zh': '產生新租戶的設定檔草稿',
        'en': 'Generate a draft config file for a new tenant',
    },
    'tenant': {
        'zh': '租戶 ID，不給就會詢問',
        'en': 'Tenant ID; asked for when omitted',
    },
    'db': {
        'zh': '要監控的種類，以逗號分隔，例如 mariadb,redis。不給就會詢問',
        'en': 'What to monitor, comma-separated, e.g. mariadb,redis. Asked for when omitted',
    },
    'output_dir': {
        'zh': '輸出目錄（預設：scaffold_output）',
        'en': 'Output directory (default: scaffold_output)',
    },
    'catalog': {
        'zh': '列出支援的 exporter 後結束',
        'en': 'List the supported exporters and exit',
    },
    'non_interactive': {
        'zh': '不詢問，缺少 --tenant 或 --db 就結束',
        'en': 'Do not ask; exit when --tenant or --db is missing',
    },
    'namespaces': {
        'zh': '這個租戶使用的 namespace，以逗號分隔，用來產生建議的抓取設定',
        'en': 'The namespaces this tenant uses, comma-separated, for the suggested scrape config',
    },
    'silent_mode': {
        'zh': '哪些嚴重度只記錄、不通知；disable 等於不設',
        'en': 'Which severities are recorded but not notified; disable is the same as not setting it',
    },
    'severity_dedup': {
        'zh': 'critical 觸發時是否壓掉同一個 warning 的通知（預設：enable）',
        'en': 'Whether a firing critical suppresses the matching warning notification (default: enable)',
    },
    'routing_receiver': {
        'zh': '通知要送到哪裡：網址，或以逗號分隔的 email',
        'en': 'Where notifications go: a URL, or email addresses separated by commas',
    },
    'routing_receiver_type': {
        'zh': '通知方式（預設：webhook）',
        'en': 'How to notify (default: webhook)',
    },
    'routing_smarthost': {
        'zh': '寄 email 用的 SMTP 伺服器，例如 smtp.example.com:587',
        'en': 'SMTP server for email, e.g. smtp.example.com:587',
    },
    'routing_group_by': {
        'zh': '依哪些 label 合併通知，以逗號分隔',
        'en': 'Labels to group notifications by, comma-separated',
    },
    'routing_group_wait': {
        'zh': '第一次通知前等多久，5s 到 5m',
        'en': 'How long to wait before the first notification, 5s to 5m',
    },
    'routing_group_interval': {
        'zh': '同一組有新告警時，隔多久再通知，5s 到 5m',
        'en': 'How long before notifying about new alerts in a group, 5s to 5m',
    },
    'routing_repeat_interval': {
        'zh': '告警沒解除時，隔多久重複通知，1m 到 72h',
        'en': 'How often to repeat while an alert is still firing, 1m to 72h',
    },
    'profile': {
        'zh': '引用這個設定檔範本（profile），另外指定的選項會蓋過它',
        'en': 'Reference this profile; options you also give override it',
    },
    'routing_profile': {
        'zh': '引用這個路由設定範本',
        'en': 'Reference this routing profile',
    },
    'topology': {
        'zh': '一個租戶對應一個 namespace（1:1）還是多個（N:1，要搭配 --namespaces）（預設：1:1）',
        'en': 'One namespace per tenant (1:1) or several (N:1, with --namespaces) (default: 1:1)',
    },
    'from_onboard': {
        'zh': '讀 onboard 產生的 onboard-hints.json，一次產生所有租戶',
        'en': 'Read the onboard-hints.json that onboard writes and generate every tenant at once',
    },
    'epilog': {
        'zh': '''範例:
  %(prog)s                                                      # 互動模式
  %(prog)s --catalog                                            # 顯示支援的 exporter 清單
  %(prog)s --tenant db-c --db mariadb,redis                     # 非互動模式
  %(prog)s --tenant db-c --db mariadb -o out/                   # 指定輸出目錄
  %(prog)s --tenant db-c --db mariadb --namespaces ns1,ns2,ns3  # 含 N:1 租戶映射''',
        'en': '''Examples:
  %(prog)s                                                      # Interactive mode
  %(prog)s --catalog                                            # Display supported exporters
  %(prog)s --tenant db-c --db mariadb,redis                     # Non-interactive mode
  %(prog)s --tenant db-c --db mariadb -o out/                   # Specify output directory
  %(prog)s --tenant db-c --db mariadb --namespaces ns1,ns2,ns3  # With N:1 tenant mapping'''
    }
}

def _h(key: str) -> str:
    """Get help text in detected language."""
    return lookup(_HELP, key, _LANG)

# ============================================================
# Rule Pack catalog — metric keys, defaults, descriptions
# ============================================================
from _rule_packs_generated import THRESHOLD_PACKS as _THRESHOLD_PACKS  # noqa: E402
from _rule_packs_generated import BUILTIN_DEFAULT_KEYS as _BUILTIN_DEFAULT_KEYS  # noqa: E402

# Scaffold-only per-pack data: what is not threshold identity (state-filter
# definitions, a dimensional example for the generated tenant YAML). The
# threshold half lives in rule-packs/threshold-registry.yaml, the SoT, and
# reaches this module generated (`_rule_packs_generated`).
# `state_filters` is the platform's one list: `da-tools init` writes it too, and
# tests/rulepacks/test_exporter_presence.py holds the example conf.d and the
# rule packs to it.
_SCAFFOLD_PACK_EXTRAS = {'kubernetes': {'state_filters': {'container_crashloop': {'reasons': ['CrashLoopBackOff'],
                                                          'severity': 'critical',
                                                          'desc': 'Detect CrashLoopBackOff '
                                                                  'containers'},
                                  'container_imagepull': {'reasons': ['ImagePullBackOff',
                                                                      'InvalidImageName'],
                                                          'severity': 'warning',
                                                          'desc': 'Detect ImagePullBackOff '
                                                                  'containers'},
                                  'maintenance': {'reasons': [],
                                                  'severity': 'info',
                                                  'default_state': 'disable',
                                                  'desc': 'Maintenance mode (most alerts do '
                                                          'not fire, a few still do)'},
                                  'unset_thresholds': {'reasons': [],
                                                       'severity': 'info',
                                                       'default_state': 'disable',
                                                       'desc': 'Name the threshold keys that serve '
                                                               'no threshold (#1200 D-A A3) and '
                                                               'the containers with no memory '
                                                               'limit (#5137)'},
                                  'pg_primary_elsewhere': {'reasons': [],
                                                           'severity': 'info',
                                                           'default_state': 'disable',
                                                           'desc': 'The PostgreSQL primary runs '
                                                                   'outside this cluster '
                                                                   '(PostgreSQLNoPrimary)'}}},
 'postgresql': {'dimensional_example': {'pg_connections{datname="orders"}': '70'}},
 'redis': {'dimensional_example': {'redis_connected_clients{instance="redis-orders:6379"}': '500',
                                   'redis_evicted_keys_rate{instance="redis-cache:6379"}': '500'}},
 'mongodb': {'dimensional_example': {'mongodb_replication_lag{rs="rs-orders"}': '30'}},
 'elasticsearch': {'dimensional_example': {'es_search_latency_ms{index="logs-prod"}': '2000'}},
 'oracle': {'dimensional_example': {'oracle_tablespace_used_percent{tablespace=~"USERS|DATA.*"}': '90',
                                    'oracle_tablespace_used_percent{tablespace="SYSTEM"}': '95:critical'}},
 'db2': {'dimensional_example': {'db2_tablespace_used_percent{tablespace=~"USERSPACE.*"}': '80'}},
 'clickhouse': {'dimensional_example': {'clickhouse_max_part_count{database=~"prod_.*"}': '200'}},
 'kafka': {'dimensional_example': {'kafka_consumer_lag{group="order-processing"}': '5000',
                                   'kafka_consumer_lag{group="analytics"}': '50000'}},
 'rabbitmq': {'dimensional_example': {'rabbitmq_queue_messages{queue="payment-events"}': '50000',
                                      'rabbitmq_queue_messages{queue="bulk-processing"}': '500000'}}}

# RULE_PACKS: the generated THRESHOLD_PACKS (exporter / rule_pack_file /
# thresholds from the registry, display / default_on from the pack catalog)
# plus the extras above. Same
# shape and API as the hand-written dict it replaces; edit thresholds in the
# registry, never here.
RULE_PACKS = {
    _name: {**_pack, **_SCAFFOLD_PACK_EXTRAS.get(_name, {})}
    for _name, _pack in _THRESHOLD_PACKS.items()
}
_unknown_extras = set(_SCAFFOLD_PACK_EXTRAS) - set(RULE_PACKS)
if _unknown_extras:  # an extras entry for a pack the registry does not have
    raise ImportError(
        f"_SCAFFOLD_PACK_EXTRAS names packs not in the threshold registry: "
        f"{sorted(_unknown_extras)}")

# 飽和類指標（metric_class == "saturation"）的 _critical 教育註解——純顯示、
# 不擋不驗。判準：有界資源用量 / backlog（容量行動）＋存在配對症狀指標。
# 詳見 docs/alerting-design-fundamentals.md〈告警設計入門〉。
SATURATION_CRITICAL_COMMENT = "# 飽和類指標的 critical 層：飽和=容量訊號，建議先確認配對症狀告警（如慢查詢），或 warning＋容量規劃"

_SATURATION_CRITICAL_RE = re.compile(r"([A-Za-z0-9_]+)_critical")


def saturation_default_keys() -> set[str]:
    """回傳 RULE_PACKS 中標記為 saturation 的 base key set（不含 `<base>_critical`）。"""
    return {
        key
        for pack in RULE_PACKS.values()
        for key, info in pack.get("thresholds", {}).items()
        if info.get("metric_class") == "saturation"
        and not key.endswith("_critical")
    }


def saturation_critical_head(at: tuple, value: object) -> str | None:
    """飽和類 `<base>_critical` 鍵上方的教育註解：`_lib_confedit.data_value` 的
    *head*（鍵路徑, 值）→ 註解文字，其他鍵 None。

    - base key 以 RULE_PACKS 的 ``metric_class == "saturation"`` set 判定
    - 任何深度的 mapping 鍵都算（租戶檔、`_profiles.yaml`）；序列項目不算
    - 註解由 da-guard 寫在該鍵上方、同縮排（ADR-203 §2：寫 conf.d 的只有 Go）
    """
    if not at or at[-1].startswith("["):
        return None
    m = _SATURATION_CRITICAL_RE.fullmatch(at[-1])
    if m and m.group(1) in saturation_default_keys():
        return SATURATION_CRITICAL_COMMENT[len("# "):]
    return None


def _pick_dbs(options: list[tuple[str, str]]) -> list[str]:
    """The DB types to monitor: each option printed as `key (label)` — the
    names the answer may use, the way `da-tools init` lists its packs — and
    the answer read by `_lib_prompt.prompt_multi`. At least one is needed:
    there is no default, so an empty answer is said and asked again, never
    "kubernetes only"; `all` picks every one."""
    print(f"\n{_t('db_question')}")
    for idx, (key, label) in enumerate(options, 1):
        print(f"  {idx:2d}. {key:20s} ({label})")
    print(_t('db_hint'))
    return _lib_prompt.prompt_multi(_ask, _t('db_ask'), [k for k, _ in options],
                                    lang=_lang(), min_picks=1, all_word=True)


def _counterexample_sentence(ce: dict) -> str:
    """The prompt framing of a measured counter-example.

    ⛔ The FACTS come from one place — `_registry_lib.counterexample_sentence`,
    the same composer the two `_defaults.yaml` writers use, over the same
    direction table the rule-pack headers and the portal render from. This
    module used to keep its own copy of the direction→wording map while its
    docstring claimed the clause was "shared by every surface"; the claim was
    false and the copy was one edit away from saying the opposite of the header
    next to it (blind review, #1344).
    """
    return counterexample_sentence(ce, _lang())


def counterexample_prompt_lines(info: dict[str, object]) -> list[str]:
    """The ⚠ line shown above a prompt whose value has a measured counter-example.

    Derived from the registry field (`value_counterexample`), never authored at
    the prompt — the rule-pack headers render the same data from the same
    source, so the two cannot disagree. Returns [] when nothing was measured,
    which reads as "no counter-example", never as "validated".
    """
    ce = info.get("value_counterexample")
    if not ce:
        return []
    return [f"  ⚠ {_counterexample_sentence(ce)}"]


def counterexample_for_key(key: str, rule_packs: dict | None = None) -> dict | None:
    """The measured counter-example for `key`, or None. Looks across both tiers.

    Re-exported from `_registry_lib`, which owns it because `init_project`
    writes the same `_defaults.yaml` and needs the same annotation. Kept
    spelled here so existing callers and tests import one obvious name.
    """
    return _registry_counterexample_for_key(
        key, RULE_PACKS if rule_packs is None else rule_packs)


def prompt_value(metric: str, info: dict[str, object], current: str | None = None,
                 *, platform_value: bool = False) -> str | None:
    """Prompt for a threshold value. Returns string or None to skip.

    #3924: pressing Enter writes nothing — the registry number is never copied
    into the tenant's file by default. ``platform_value`` marks a key the
    readers build in with the platform's number (``arming: default``):
    omitting it serves that number and follows the platform's later
    calibration, so Enter keeps it. Every other key (``arming: operator``, and
    every ``<base>_critical``) has no platform value: the registry number is
    SHOWN as a reference — the only starting point an operator has — and Enter
    skips the key, which serves nothing for it.

    A tenant's OWN prior value (``current``) is still the Enter-default: that
    one is not a platform assertion.

    ⛔ Any measured counter-example is printed FIRST, for both kinds of key.
    The text is derived from ``value_counterexample`` rather than restated
    here, so this docstring cannot drift away from the registry.
    """
    for line in counterexample_prompt_lines(info):
        print(line)
    if current:
        prompt = f"  {metric} [{info['desc']}] ({current} {info['unit']}): "
    elif platform_value:
        prompt = _t('value_platform', metric=metric, desc=info['desc'],
                    value=info['value'], unit=info['unit'])
    else:
        prompt = _t('value_reference', metric=metric, desc=info['desc'],
                    value=info['value'], unit=info['unit'])
    raw = _ask(prompt).strip()
    if not raw:
        return current or None
    if raw.lower() in ("skip", "disable"):
        return raw if raw.lower() == "disable" else None
    return raw


def generate_defaults(selected_dbs: list[str]) -> dict:
    """Generate _defaults.yaml content.

    #3924: no threshold key of the registry is written, neither as a value
    under ``defaults:`` nor as a name under ``optional_overrides:``. Every
    registry key is in the readers' built-in layer (#3832, #4163): one the
    platform ships armed is valued with the platform's number, and every other
    one is valued off, so a tenant, subtree or profile that gives it a value is
    served without the root declaring it. A copy here would pin the day's
    number (#3832 decision 7) or arm, for every tenant, a value only the
    deployment can calibrate. Which keys of the selected packs have no platform
    value, and how many tenants set them: ``da-tools validate-config``
    (platform_defaults).

    Sections:

      * ``dimensions``     — the labels a dimensional key may carry and still
        be served (#3475); this file is the only declaration a GitOps
        deployment has.
      * ``state_filters``  — the switches the rule packs read.
    """
    k8s = RULE_PACKS["kubernetes"]
    state_filters = {
        k: {kk: vv for kk, vv in v.items() if kk != "desc"}
        for k, v in k8s["state_filters"].items()
    }
    out: dict = {}
    dimensions = shipped_dimensions_for_packs(["kubernetes", *selected_dbs], RULE_PACKS)
    if dimensions:
        out["dimensions"] = dimensions
    out["state_filters"] = state_filters
    return out


def prompt_tenant_overrides(selected_dbs: list[str]) -> dict:
    """互動式收集 tenant 覆寫（原 generate_tenant 內的 _ask()/print() 邏輯）。

    逐項詢問並收集：metric 閾值覆寫 → 維護模式 → 靜音模式 → 嚴重度去重 →
    告警路由。prompt 提示字串（zh 文字；en 在 ``_TEXT``）、預設值與詢問次序與抽出前逐字相同（互動 UX 為契約），
    **例外**是閾值：#3924 起按 Enter 不寫任何值——平台給值的鍵沿用平台值，
    其餘的鍵跳過（見 ``prompt_value``）。
    僅在 ``generate_tenant(interactive=True)`` 路徑被呼叫。

    Args:
        selected_dbs: DB 型別 key 清單（決定 metric 覆寫 prompt 的數量與順序）。

    Returns:
        dict — 收集到的覆寫（metric key → 值字串，外加視答案而定的
        ``_state_maintenance`` / ``_silent_mode`` / ``_severity_dedup`` /
        ``_routing``）。未觸發任何覆寫時回傳空 dict。
    """
    tenant_config = {}

    for db in selected_dbs:
        pack = RULE_PACKS.get(db)
        if not pack:
            continue

        # Every threshold key of the pack, each asked once (#3924: no key is
        # declared in `_defaults.yaml` any more — every one is built in, so a
        # `<base>_critical` always has its base and is asked too).
        for key, info in pack.get("thresholds", {}).items():
            val = prompt_value(key, info,
                               platform_value=key in _BUILTIN_DEFAULT_KEYS)
            if val and val != "skip":
                tenant_config[key] = val

    # Always add maintenance state control (disabled by default)
    # v1.7.0: supports structured format with expires for auto-deactivation
    enable_maint = _ask(_t('ask_maintenance')).strip().lower()
    if enable_maint == "y":
        expires_str = _ask(_t('ask_expires')).strip()
        if expires_str:
            reason_str = _ask(_t('ask_reason')).strip()
            maint_obj = {"target": "enable", "expires": expires_str}
            if reason_str:
                maint_obj["reason"] = reason_str
            tenant_config["_state_maintenance"] = maint_obj
        else:
            tenant_config["_state_maintenance"] = "enable"

    # Silent mode: alerts fire (TSDB records) but notifications suppressed
    # v1.7.0: supports structured format with expires for auto-deactivation
    print(_t('silent_menu'))
    silent_choice = _ask(_t('ask_silent')).strip()
    silent_map = INTERACTIVE_SILENT_TARGETS
    if silent_choice in silent_map:
        expires_str = _ask(_t('ask_expires')).strip()
        if expires_str:
            reason_str = _ask(_t('ask_reason')).strip()
            silent_obj = {"target": silent_map[silent_choice], "expires": expires_str}
            if reason_str:
                silent_obj["reason"] = reason_str
            tenant_config["_silent_mode"] = silent_obj
        else:
            tenant_config["_silent_mode"] = silent_map[silent_choice]

    # Severity dedup: control warning↔critical notification deduplication
    print(_t('dedup_menu'))
    dedup_choice = _ask(_t('ask_dedup')).strip()
    if dedup_choice == "2":
        tenant_config["_severity_dedup"] = "disable"

    # Alert routing: tenant-managed notification destination
    print(_t('routing_menu'))
    receiver_type = _ask(_t('ask_receiver_type')).strip().lower() or "webhook"
    receiver_obj = None
    if receiver_type == "webhook":
        url = _ask("  Webhook URL: ").strip()
        if url:
            receiver_obj = {"type": "webhook", "url": url}
    elif receiver_type == "email":
        to = _ask(_t('ask_email_to')).strip()
        smarthost = _ask(_t('ask_smarthost')).strip()
        if to and smarthost:
            receiver_obj = {"type": "email", "to": [t.strip() for t in to.split(",")],
                            "smarthost": smarthost}
    elif receiver_type == "slack":
        api_url = _ask("  Slack API URL: ").strip()
        if api_url:
            receiver_obj = {"type": "slack", "api_url": api_url}
            channel = _ask(_t('ask_channel')).strip()
            if channel:
                receiver_obj["channel"] = channel
    elif receiver_type == "teams":
        webhook_url = _ask("  Teams Webhook URL: ").strip()
        if webhook_url:
            receiver_obj = {"type": "teams", "webhook_url": webhook_url}
    elif receiver_type == "rocketchat":
        url = _ask("  Rocket.Chat Webhook URL: ").strip()
        if url:
            receiver_obj = {"type": "rocketchat", "url": url}
    elif receiver_type == "pagerduty":
        service_key = _ask("  PagerDuty Service Key: ").strip()
        if service_key:
            receiver_obj = {"type": "pagerduty", "service_key": service_key}
    else:
        print(_t('unknown_receiver', kind=receiver_type))

    if receiver_obj:
        routing = {"receiver": receiver_obj}

        group_by = _ask(_t('ask_group_by')).strip()
        routing["group_by"] = ([g.strip() for g in group_by.split(",")]
                               if group_by else ["alertname", "tenant"])
        routing["group_wait"] = _ask(_t('ask_group_wait')).strip() or "30s"
        routing["group_interval"] = _ask(_t('ask_group_interval')).strip() or "5m"
        routing["repeat_interval"] = _ask(_t('ask_repeat_interval')).strip() or "4h"

        tenant_config["_routing"] = routing

    return tenant_config


def generate_tenant(tenant_name: str, selected_dbs: list[str], interactive: bool = False) -> dict:
    """Generate tenant YAML content.

    純組裝：``interactive=True`` 時委派 ``prompt_tenant_overrides`` 逐項收集覆寫，
    否則為空覆寫（non-interactive 一律繼承 _defaults.yaml，不寫 metric 覆寫）。
    本函式本身不再直接呼叫 _ask()/print()——互動 I/O 全在 prompt_tenant_overrides。
    """
    tenant_config = prompt_tenant_overrides(selected_dbs) if interactive else {}
    return {"tenants": {tenant_name: tenant_config}} if tenant_config else {"tenants": {tenant_name: {}}}


def build_receiver_from_args(receiver_type: str, receiver_value: str, smarthost: str | None = None) -> dict:
    """從 CLI 參數建立 receiver dict。

    將 receiver_type + receiver_value 組合為結構化的 receiver 物件，
    供 generate_alertmanager_routes.py 消費。

    Args:
        receiver_type: 接收器類型（webhook, email, slack, teams, rocketchat, pagerduty）。
        receiver_value: 接收器地址（URL、email 清單、service key 等）。
        smarthost: 僅 email 類型需要的 SMTP smarthost。

    Returns:
        dict — 結構化 receiver 物件，如 ``{"type": "webhook", "url": "..."}}``。
    """
    receiver_obj = {"type": receiver_type}
    if receiver_type == "webhook":
        receiver_obj["url"] = receiver_value
    elif receiver_type == "email":
        receiver_obj["to"] = [t.strip() for t in receiver_value.split(",")]
        receiver_obj["smarthost"] = smarthost or "localhost:25"
    elif receiver_type == "slack":
        receiver_obj["api_url"] = receiver_value
    elif receiver_type == "teams":
        receiver_obj["webhook_url"] = receiver_value
    elif receiver_type == "rocketchat":
        receiver_obj["url"] = receiver_value
    elif receiver_type == "pagerduty":
        receiver_obj["service_key"] = receiver_value
    return receiver_obj


def generate_report(tenant_name: str, selected_dbs: list[str], output_dir: str, namespaces: str | None = None) -> str:
    """Generate scaffold report with deployment instructions."""
    lines = [
        f"# Scaffold Report — {tenant_name}",
        f"# Generated by scaffold_tenant.py",
        "",
        "## 生成檔案",
        f"  - {output_dir}/{CONFD_DIR}/{tenant_name}.yaml (tenant 閾值設定)",
        f"  - {output_dir}/{CONFD_DIR}/_defaults.yaml (平台預設值)",
    ]

    if namespaces:
        lines.append(f"  - {output_dir}/{relabel_snippet_name(tenant_name)} (Prometheus relabel snippet)")

    lines.extend([
        "",
        "## Rule Packs (已預載於平台)",
        "  所有核心 Rule Packs (包含自我監控) 已透過 Projected Volume 預載於平台中。",
        "  未部署 exporter 的 pack 不會產生 metrics，alert 不會誤觸發。",
        "",
    ])

    for db in selected_dbs:
        pack = RULE_PACKS.get(db)
        if pack:
            lines.append(f"  ✅ {pack['display']} — 已預載")

    # 飽和類指標教育段 — 僅當所選 pack 含 metric_class == saturation 的鍵時
    saturation_keys = sorted({
        key
        for db in selected_dbs
        for key, info in (RULE_PACKS.get(db) or {}).get("thresholds", {}).items()
        if info.get("metric_class") == "saturation"
        and not key.endswith("_critical")
    })
    if saturation_keys:
        lines.extend([
            "",
            "## 飽和類指標的 critical 層（教育提示）",
            "  飽和=容量訊號，建議先確認配對症狀告警（如慢查詢），或 warning＋容量規劃。",
            f"  詳見〈告警設計入門〉：{DOCS_SITE_BASE}"
            "alerting-design-fundamentals/",
            "  本租戶可用的飽和類 _critical 鍵：",
        ])
        lines.extend(f"    - {key}_critical" for key in saturation_keys)

    # Helm deployment command (no rule pack overlays needed)
    lines.extend(["", "## 部署指令", ""])

    lines.append("```bash")
    lines.append("# 部署/更新 threshold-exporter (Rule Packs 已內建，無需額外 -f)")
    lines.append("# 上面兩個檔放進你的 conf.d 後：組裝成不可變的 ConfigMap 切片（ADR-207），")
    lines.append("# 先套用切片，再以切片清單安裝。chart 的版本釘法與 CI 寫法見")
    lines.append(f"#    {DOCS_SITE_BASE}integration/gitops-deployment/")
    lines.append("da-tools guard confd-split --config-dir <你的 conf.d> --out-dir shards --custom-alert-rules configmap")
    lines.append("kubectl apply --server-side -n monitoring -f shards/configmaps.yaml -f shards/custom-alert-rules.yaml")
    lines.append("helm upgrade --install threshold-exporter "
                 "oci://ghcr.io/vencil/charts/threshold-exporter \\")
    lines.append("  -n monitoring \\")
    lines.append("  -f shards/values.yaml")
    lines.append("```")

    # Prometheus relabel_configs (if namespaces provided)
    if namespaces:
        lines.extend([
            "",
            "## Prometheus N:1 Tenant Mapping",
            "",
            f"Relabel configs have been generated for namespace mapping: {namespaces}",
            "",
            "```bash",
            f"# Append to the end of the `{_lib_metric_sources.TENANT_EXPORTER_JOB}` job's relabel_configs:",
            f"cat {output_dir}/{relabel_snippet_name(tenant_name)}",
            "```",
            "",
            "The steps drop only targets with no namespace or Pod, so the job's other "
            "tenants stay scraped.",
        ])

    # ConfigMap patching
    lines.extend([
        "",
        "## 掛載 Tenant Config",
        "",
        "```bash",
        "# 方法 1: 複製到你的 conf.d/（GitOps 流程走這條）",
        f"cp {output_dir}/{CONFD_DIR}/{tenant_name}.yaml conf.d/",
        "",
        "# 方法 2: 複製後只改單一閾值（編輯本機 conf.d，不連叢集）",
        f"da-tools patch-config {tenant_name} <metric_key> <value> --config-dir conf.d/",
        "```",
        "",
        "## 驗證",
        "",
        "```bash",
        "# 純讀設定，不需要叢集：",
        f"da-tools diagnose {tenant_name} --config-dir conf.d/",
        "",
        "# 下面要連得到叢集／Prometheus（裸 diagnose 會去讀 ConfigMap）：",
        f"da-tools diagnose {tenant_name}",
    ])

    # `check-alert` needs an alert name, and the only one this report ever
    # named was MariaDB's — unconditionally, including for tenants that never
    # selected the mariadb pack. Naming an alert the tenant does not have is
    # the same failure mode as naming a file they do not have (#1447), so it
    # is emitted only when that pack is in play.
    if "mariadb" in (selected_dbs or []):
        lines.append(
            f"da-tools check-alert MariaDBHighConnections {tenant_name}")
    lines.extend([
        "```",
        "",
        f"（`da-tools` 的取得方式見 {DOCS_INSTALL_URL}）",
        "⛔ 需要叢集的那幾個要 kubectl 與叢集存取權，而 da-tools 映像本身不含 "
        "kubectl——在映像裡跑會是 `FileNotFoundError: 'kubectl'`。",
    ])

    return "\n".join(lines)


def _die(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(EXIT_CALLER_ERROR)


#: #4014: the conf.d files of a run (`<tenant>.yaml`, `_defaults.yaml`) go
#: to this tool's draft conf.d under its own dot-directory
#: (`_lib_write_check.DRAFT_ROOTS`, where why it is dot-prefixed and one per
#: tool is said, once): they are a draft to copy into conf.d (the report says so), and `-o` at a served conf.d used to
#: replace its root `_defaults.yaml` whole — every other tenant's keys
#: undeclared — and serve the new tenant.
CONFD_DIR = _lib_write_check.draft_confd_rel("scaffold_tenant")


def _write_confd_files(out: Path, files: list) -> None:
    """Every conf.d file of the run through ONE `da-guard write` batch (ADR-203
    §2: only Go writes conf.d; #3206 step 10c-3) into the draft conf.d under
    *out* (`CONFD_DIR`, #4014): each as typed values (key
    order as generated) with its comments, every file replacing what is at
    its path (as this tool always has: a fresh path is a create). Go writes
    the text and judges the whole tree once and writes all of them or none;
    `_lib_confedit.write_all_or_exit` names every refused file and its
    reason (a write stopped part-way: the files left) and exits 2. A tree
    that is already not servable and a value with no type the contract
    carries end the run with rc 2 before the batch, nothing written."""
    import _lib_parse_tree
    entries = []
    for f in files:
        try:
            entries.append(f.entry(replace=True))
        except ValueError as exc:
            _die(_t('nothing_written', what=f"{f.rel}: {exc}"))
    conf_dir = out / CONFD_DIR
    try:
        # A tree that is already broken is not written into (#3206).
        _lib_write_check.require_output_tree(out)
        # #4014: a draft holding an earlier run's tenant is another tenant
        # in it — refused before anything is written or made.
        refusal = _lib_write_check.refuse_draft_layout(
            out, "scaffold_tenant", [e["path"] for e in entries],
            why="an earlier run's tenant file is another tenant in the draft, #4014")
    except _lib_parse_tree.ParseTreeError as exc:
        _die(_t('cannot_judge_tree', out=out, exc=exc))
    if refusal:
        _die(_t('nothing_written', what=refusal))
    # da-guard's --config-dir: made only when the batch is sent, and removed
    # again (left empty) when it is not written — a failed run leaves no
    # output directory behind (#3206).
    _lib_confedit.write_all_or_exit(
        conf_dir, entries, tool="scaffold_tenant",
        make_root=lambda: ensure_dir_or_die(conf_dir, flag=_OUTPUT_FLAG))


_DEFAULTS_HEADER = (
    "# _defaults.yaml — Platform-managed global settings\n"
    "# Generated by scaffold_tenant.py\n"
    "#\n"
    "# 規則包的閾值都內建在讀取端（exporter、da-guard、tenant-api），所以\n"
    "# defaults: 不列它們：平台出貨即啟用的鍵用平台值，其餘的鍵沒有平台值\n"
    "# （依部署校準），由租戶、子目錄或 profile 給值才送。在 defaults: 的寫法：\n"
    "#   不寫             → 平台值（跟著平台之後的校準），或不送\n"
    "#   <鍵>: <數字>     → 每個租戶都用這個數字（釘住）\n"
    "#   <鍵>: \"disable\"  → 每個租戶都關閉；子目錄、profile 或租戶給了值就開回\n"
    "# 有哪些鍵、平台值與設了值的租戶數：da-tools validate-config\n"
    "# --config-dir <這個目錄> 的 platform_defaults 列。"
)


def defaults_confd_file(defaults_data: dict) -> "_lib_confedit.NewFile":
    """`_defaults.yaml` of a run, with its header (no threshold key is in
    it, #3924, so there is no counter-example to annotate)."""
    return _lib_confedit.NewFile("_defaults.yaml", defaults_data,
                                 _lib_confedit.comment_block(_DEFAULTS_HEADER))


def tenant_confd_file(tenant_name: str, tenant_data: dict) -> "_lib_confedit.NewFile":
    """`<tenant>.yaml`: the header, and the saturation note above each
    saturation `<base>_critical`."""
    try:
        _lib_confedit.comment_field("the tenant id", tenant_name, line=True)
    except ValueError as exc:
        _die(_t('nothing_written', what=exc))
    # #3924: one rule for every threshold key — each is built in (#3832,
    # #4163), with the platform's number or off — so the header needs no key
    # list and no per-population sentence (it used to append the declared
    # keys and a `<base>_critical` paragraph read off `_defaults.yaml`).
    head = _lib_confedit.comment_block("\n".join([
        f"# {tenant_name}.yaml — Tenant-managed thresholds",
        "# Generated by scaffold_tenant.py",
        "# 三態: 數值=Custom, 省略=平台值（沒有平台值的鍵省略就是不送）, \"disable\"=停用",
        "# 沒有平台值的鍵（依部署校準）與 <鍵>_critical 都在這裡給值；有哪些、平台值多少：",
        "# da-tools validate-config 的 platform_defaults 列。",
    ]))
    # 飽和類 _critical 鍵上方插入教育註解（純顯示；API 全檔重寫不保留）。
    return _lib_confedit.NewFile(f"{tenant_name}.yaml", tenant_data, head,
                                 node_head=saturation_critical_head)


def _plan_outputs(output_dir: str, tenant_name: str, defaults_data: dict, tenant_data: dict,
                  report: str, relabel_snippet: str | None = None,
                  *, with_defaults: bool = True,
                  ) -> tuple[list, list]:
    """`(conf.d files [_lib_confedit.NewFile], every other write [(path,
    text)])` of one tenant's outputs; nothing is written here (nor the
    output directory created: the conf.d batch does that). *with_defaults* False leaves `_defaults.yaml` to
    the caller (`--from-onboard` writes one for all its tenants)."""
    out = Path(output_dir)

    confd = []
    if with_defaults:
        confd.append(defaults_confd_file(defaults_data))
    confd.append(tenant_confd_file(tenant_name, tenant_data))

    # Every other file, in the order it is written (after the conf.d batch).
    writes = []
    # relabel_configs (N:1 topology) — a Prometheus snippet, not a conf.d file.
    # Named so no conf.d reader takes it for one (#3671: a `.yaml` here was a
    # tenant file whose top-level `relabel_configs:` no reader reads).
    if relabel_snippet:
        writes.append((str(out / relabel_snippet_name(tenant_name)), relabel_snippet))
    writes.append((str(out / "scaffold-report.txt"), report))
    return confd, writes


def relabel_snippet_name(tenant_name: str) -> str:
    """The N:1 topology's Prometheus relabel snippet, written beside the
    conf.d files: a name no conf.d reader scans (not a config extension)."""
    return f"relabel_configs-{tenant_name}.txt"


def _refuse_config_named_extras(writes: list) -> None:
    """Every file written beside the conf.d batch must be one no conf.d
    reader reads — da-guard's own name verdict (`config_extension`), the
    rule the exporter's walk applies — or it lands in the tree as a tenant
    file outside the batch's judgement (#3671). Nothing is written."""
    import _lib_parse_tree
    names = [Path(p).name for p, _ in writes]
    try:
        verdict = _lib_parse_tree.classify_names(names)
    except _lib_parse_tree.ParseTreeError as exc:
        _die(_t('cannot_judge_names', exc=exc))
    read = sorted(n for n, e in verdict.items() if e.config_extension)
    if read:
        _die(_t('read_as_config', names=', '.join(read)))


def _perform_writes(out: Path, confd: list, writes: list) -> None:
    """The conf.d batch (all or nothing), then every other file."""
    _refuse_config_named_extras(writes)
    _write_confd_files(out, confd)
    for f in confd:
        print(f"  📄 {out / CONFD_DIR / f.rel}")
    for path, content in writes:
        write_operator_output_or_die(path, content, flag=_OUTPUT_FLAG)
        print(f"  📄 {path}")


def write_outputs(output_dir: str, tenant_name: str, defaults_data: dict, tenant_data: dict, report: str, relabel_snippet: str | None = None) -> None:
    """Write all output files: the conf.d ones through one `da-guard write`
    batch (ADR-203 §2, #3206 10c-3: Go writes the text, judges the tree once,
    writes all or none; otherwise rc 2 and nothing written), then the rest."""
    _refuse_invalid_tenant_id(tenant_name)
    confd, writes = _plan_outputs(output_dir, tenant_name, defaults_data, tenant_data,
                                  report, relabel_snippet)
    _perform_writes(Path(output_dir), confd, writes)


def print_catalog() -> None:
    """Print the supported exporter catalog."""
    print("\n╔══════════════════════════════════════════════════════════════╗")
    print("║          Dynamic Alerting — Supported Exporters            ║")
    print("╠══════════════════════════════════════════════════════════════╣")
    for key, pack in RULE_PACKS.items():
        metrics = ", ".join(k for k in pack.get("thresholds", {})
                            if not k.endswith("_critical"))
        print(f"║ {_t('catalog_preloaded')} {pack['display']:<45}║")
        print(f"║   Exporter: {pack['exporter']:<44}║")
        print(f"║   Metrics:  {metrics:<44}║")
        print(f"║   Rule Pack: {pack['rule_pack_file']:<43}║")
        print("╠══════════════════════════════════════════════════════════════╣")
    print("╚══════════════════════════════════════════════════════════════╝")


def generate_relabel_snippet(tenant: str, namespaces: str | list[str], tenant_label: str = "tenant") -> str:
    """
    Generate the Prometheus relabel_configs steps that map an N:1 tenant's
    namespaces onto its tenant id (#4890).

    The steps go at the END of the shared `tenant-exporters` job
    (_lib_metric_sources.TENANT_EXPORTER_JOB): after its `tenant` <- namespace
    step, since the last write wins. They keep no namespace list — a
    namespace `keep` in the shared job would drop every other tenant's
    targets, and a second tenant's snippet would drop the first's. They end
    with the standard tail for `namespace` and `pod`
    (_lib_metric_sources.standard_tail, #4883: the scrape contract
    TENANT-NAMESPACE / TENANT-POD that diagnose relies on to find the
    tenant's Pods), whose keeps drop only a target with no namespace or Pod;
    appended after the job's own tail, they are the last writers again.
    tests/ops/test_scaffold_tenant.py runs the snippet through that contract.

    Args:
        tenant: Tenant name
        namespaces: List of K8s namespace names (or comma-separated string)
        tenant_label: Label name to set (default: "tenant")

    Returns:
        YAML string with relabel_configs section
    """
    # Parse namespaces if string
    if isinstance(namespaces, str):
        ns_list = [ns.strip() for ns in namespaces.split(",") if ns.strip()]
    else:
        ns_list = list(namespaces)

    if not ns_list:
        return ""

    # Namespace names are DNS labels: nothing in them is special to RE2 but
    # escape all the same, so the regex matches exactly these names. A `-`
    # outside a class is literal in RE2, so it stays readable as written.
    ns_regex = "|".join(re.escape(ns).replace("\\-", "-") for ns in ns_list)

    relabel_config = {
        "relabel_configs": [
            {
                "source_labels": ["__meta_kubernetes_namespace"],
                "regex": ns_regex,
                "target_label": tenant_label,
                "replacement": tenant,
            },
            *_lib_metric_sources.standard_tail("namespace"),
            *_lib_metric_sources.standard_tail("pod"),
        ]
    }

    job = _lib_metric_sources.TENANT_EXPORTER_JOB
    yaml_lines = [
        f"# Prometheus relabel_configs for N:1 tenant mapping: tenant {tenant}",
        f"# Append these steps to the END of the `{job}` job's relabel_configs,",
        "# after its `tenant` <- __meta_kubernetes_namespace step (the last write wins).",
        "# They keep no namespace list, so the job's other tenants stay scraped (only",
        "# targets with no namespace or Pod are dropped); the job's own namespace keep",
        "# must already admit these namespaces. Paste the list items, not the key.",
        "# The `namespace` and `pod` copies, each followed by its keep, are the scrape",
        "# contract's standard tail, which diagnose relies on: they must stay last.",
        "",
    ]
    yaml_lines.append(yaml.dump(relabel_config, default_flow_style=False, allow_unicode=True, sort_keys=False).rstrip())

    return "\n".join(yaml_lines)


def run_interactive(output_dir: str) -> None:
    """Full interactive mode."""
    print("=" * 60)
    print(_t('banner'))
    print("=" * 60)

    # Step 1: Tenant name
    tenant_name = _ask(_t('ask_tenant')).strip()
    if not tenant_name:
        print(_t('tenant_empty'), file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    _refuse_invalid_tenant_id(tenant_name)

    # Step 2: Select DB types
    db_options = [(k, v["display"]) for k, v in RULE_PACKS.items() if k != "kubernetes"]
    selected_dbs = _pick_dbs(db_options)
    # Always include kubernetes
    selected_dbs = ["kubernetes"] + selected_dbs

    print(_t('selected', dbs=', '.join(selected_dbs)))

    # Step 3: Configure thresholds
    customize = _ask(_t('ask_customize')).strip().lower()
    interactive_thresholds = customize == "y"

    # Step 4: N:1 tenant mapping (optional)
    namespaces = None
    ns_input = _ask(_t('ask_namespaces')).strip()
    if ns_input:
        namespaces = ns_input

    # Step 5: Profile assignment (optional, v1.12.0)
    profile_name = None
    profile_input = _ask(_t('ask_profile')).strip()
    if profile_input:
        profile_name = profile_input

    # Generate
    print(_t('generating'))
    defaults_data = generate_defaults(selected_dbs)
    tenant_data = generate_tenant(tenant_name, selected_dbs, interactive=interactive_thresholds)

    # Add _profile if specified (v1.12.0)
    if profile_name:
        tenant_data["tenants"][tenant_name]["_profile"] = profile_name

    relabel_snippet = generate_relabel_snippet(tenant_name, namespaces) if namespaces else None
    report = generate_report(tenant_name, selected_dbs, output_dir, namespaces=namespaces)

    # Write
    print(_t('writing_to', dir=output_dir))
    write_outputs(output_dir, tenant_name, defaults_data, tenant_data, report, relabel_snippet=relabel_snippet)

    # Summary
    print("\n" + "=" * 60)
    print(_t('done'))
    print("=" * 60)

    print(_t('preloaded'))
    print(_t('see_report', path=f"{output_dir}/scaffold-report.txt"))


def _refuse_invalid_tenant_id(*tenant_names: object) -> None:
    """ADR-202: the id becomes a conf.d key and a file name — refuse what the
    tenant-id rule refuses (rc 2, the caller's input), before writing ANY
    file: every invalid id is named, and nothing is written for the valid
    ones either (a partial conf.d is not what the caller asked for)."""
    invalid = [t for t in tenant_names if not is_valid_tenant_id(t)]
    if not invalid:
        return
    for t in invalid:
        print(_t('invalid_tenant_id', tenant=repr(t), rule=tenant_id_rule()[1]),
              file=sys.stderr)
    sys.exit(EXIT_CALLER_ERROR)


def run_non_interactive(args: argparse.Namespace) -> None:
    """Non-interactive mode with CLI args."""
    tenant_name = args.tenant
    selected_dbs = ["kubernetes"] + [db.strip() for db in args.db.split(",")]
    output_dir = args.output_dir

    # Validate DB choices
    for db in selected_dbs:
        if db not in RULE_PACKS:
            print(_t('unsupported_db', db=db), file=sys.stderr)
            print(_t('supported_dbs', dbs=', '.join(RULE_PACKS.keys())), file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)

    print(_t('generating_tenant', tenant=tenant_name, dbs=', '.join(selected_dbs)))
    defaults_data = generate_defaults(selected_dbs)
    tenant_data = generate_tenant(tenant_name, selected_dbs, interactive=False)

    # Apply --profile if specified (v1.12.0)
    profile_name = getattr(args, "profile", None)
    if profile_name:
        tenant_data["tenants"][tenant_name]["_profile"] = profile_name

    # Apply --silent-mode if specified
    silent_mode = getattr(args, "silent_mode", None)
    if silent_mode and silent_mode != "disable":
        tenant_data["tenants"][tenant_name]["_silent_mode"] = silent_mode

    # Apply --severity-dedup if specified (only write if not default)
    severity_dedup = getattr(args, "severity_dedup", "enable")
    if severity_dedup == "disable":
        tenant_data["tenants"][tenant_name]["_severity_dedup"] = "disable"

    # Apply --routing-receiver if specified
    # Platform defaults are applied for timing params when not explicitly provided,
    # ensuring generated config is complete for generate_alertmanager_routes.py
    routing_receiver = getattr(args, "routing_receiver", None)
    if routing_receiver:
        receiver_type = getattr(args, "routing_receiver_type", "webhook")
        smarthost = getattr(args, "routing_smarthost", None)
        receiver_obj = build_receiver_from_args(receiver_type, routing_receiver, smarthost)
        routing = {"receiver": receiver_obj}

        # group_by: use explicit value or platform default
        routing_group_by = getattr(args, "routing_group_by", None)
        routing["group_by"] = (
            [g.strip() for g in routing_group_by.split(",")]
            if routing_group_by
            else ["alertname", "tenant"]
        )

        # Timing params: use explicit value or platform default
        routing["group_wait"] = getattr(args, "routing_group_wait", None) or "30s"
        routing["group_interval"] = getattr(args, "routing_group_interval", None) or "5m"
        routing["repeat_interval"] = getattr(args, "routing_repeat_interval", None) or "4h"

        tenant_data["tenants"][tenant_name]["_routing"] = routing

    # v2.1.0 ADR-104: Apply --routing-profile if specified
    routing_profile = getattr(args, "routing_profile", None)
    if routing_profile:
        tenant_data["tenants"][tenant_name]["_routing_profile"] = routing_profile

    # Apply --namespaces if specified (N:1 topology)
    namespaces = getattr(args, "namespaces", None)
    relabel_snippet = None
    if namespaces:
        relabel_snippet = generate_relabel_snippet(tenant_name, namespaces)

    topology = getattr(args, "topology", "1:1")
    if topology == "N:1" and not namespaces:
        print(_t('topology_needs_namespaces'), file=sys.stderr)

    report = generate_report(tenant_name, selected_dbs, output_dir, namespaces=namespaces)

    print(_t('writing_to', dir=output_dir))
    write_outputs(output_dir, tenant_name, defaults_data, tenant_data, report,
                  relabel_snippet=relabel_snippet)

    print(_t('done_non_interactive'))


#: --from-onboard: onboard-hints.json, a JSON object (#3445).
ONBOARD_HINTS_DOCUMENT = _lib_input.Document("json", dict)


def run_from_onboard(args: argparse.Namespace) -> None:
    """Auto-scaffold tenants from onboard-hints.json.

    Reads hints produced by onboard_platform.py and generates config
    for each tenant with pre-filled DB types and routing hints.
    """
    # #3415 / #3445: the path and the content judged by the lib — missing,
    # not a file, not openable, not UTF-8, not JSON, not an object: rc 2,
    # the flag and the path named (a top level that was no object was an
    # AttributeError traceback).
    hints = _lib_input.document(args, "from_onboard", lang=_LANG)

    tenants = hints.get("tenants", [])
    if not tenants:
        # #452: readable-but-empty hints = unusable input = caller error,
        # consistent with the "cannot read hints" sibling above.
        print(_t('onboard_no_tenants'), file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # ADR-202: judged before the first file is written — and before the
    # de-duplication below, which hashes each id (a list there is named
    # here, not a TypeError).
    _refuse_invalid_tenant_id(*tenants)
    # A tenant named twice is scaffolded once (in its first place): two
    # `<t>.yaml` in one batch are a caller error to da-guard write (#3206).
    tenants = list(dict.fromkeys(tenants))

    output_dir = args.output_dir
    print(_t('onboard_start', n=len(tenants)))

    # One `_defaults.yaml` for the run, of every pack any tenant selected
    # (#3206 10c-3). Each tenant used to plan its own, and the last one
    # written won: every other tenant's pack defaults (and declared keys) were
    # gone from the file its tenant file points at.
    per_tenant: list = []
    union_dbs: list = []
    for tenant_name in tenants:
        # Resolve DB types from hints, fallback to kubernetes only
        db_list = hints.get("db_types", {}).get(tenant_name, [])
        selected_dbs = ["kubernetes"] + [db for db in db_list if db in RULE_PACKS]
        per_tenant.append((tenant_name, selected_dbs))
        union_dbs += [db for db in selected_dbs if db not in union_dbs]
    defaults_data = generate_defaults(union_dbs)

    all_confd: list = [defaults_confd_file(defaults_data)]
    all_writes: list = []
    # #3798: one scaffold-report.txt for the run, every tenant's report in
    # it (each tenant used to write the whole file; the last one won).
    report_path = str(Path(output_dir) / "scaffold-report.txt")
    reports: list = []
    for tenant_name, selected_dbs in per_tenant:
        print(f"\n  {tenant_name}: DBs={', '.join(selected_dbs)}")
        tenant_data = generate_tenant(tenant_name, selected_dbs, interactive=False)

        # Apply routing hints if available
        routing_hint = hints.get("routing_hints", {}).get(tenant_name, {})
        if routing_hint and routing_hint.get("receiver_type"):
            # Routing hints provide structure but receivers need actual URLs
            # which onboard can extract from Alertmanager config
            routing = {}
            if routing_hint.get("group_wait"):
                routing["group_wait"] = routing_hint["group_wait"]
            if routing_hint.get("group_interval"):
                routing["group_interval"] = routing_hint["group_interval"]
            if routing_hint.get("repeat_interval"):
                routing["repeat_interval"] = routing_hint["repeat_interval"]
            if routing:
                tenant_data["tenants"][tenant_name].setdefault("_routing", {}).update(routing)

        report = generate_report(tenant_name, selected_dbs, output_dir)
        confd, writes = _plan_outputs(output_dir, tenant_name, defaults_data,
                                      tenant_data, report, with_defaults=False)
        all_confd += confd
        all_writes += [(path, text) for path, text in writes if path != report_path]
        reports.append(report)
    all_writes.append((report_path, "\n".join(reports)))

    # ADR-203 §2 (#2906, #3206 10c-3): every tenant's conf.d files go in one
    # `da-guard write` batch — all or nothing.
    _perform_writes(Path(output_dir), all_confd, all_writes)
    print(_t('onboard_done', n=len(tenants), dir=output_dir))


def main() -> None:
    """CLI entry point: Interactive tenant config generator for Dynamic Alerting."""
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description=_h('description'),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_h('epilog'),
    )
    parser.add_argument("--tenant", metavar="ID", help=_h('tenant'))
    parser.add_argument("--db", metavar="LIST", help=_h('db'))
    parser.add_argument("-o", "--output-dir", default="scaffold_output", type=output_dir_type(),
                        metavar="DIR",
                        help=_h('output_dir'))
    parser.add_argument("--catalog", action="store_true", help=_h('catalog'))
    parser.add_argument("--non-interactive", action="store_true", help=_h('non_interactive'))
    parser.add_argument("--namespaces", metavar="LIST", help=_h('namespaces'))
    parser.add_argument("--routing-profile", metavar="NAME", help=_h('routing_profile'))
    parser.add_argument("--topology", choices=["1:1", "N:1"], default="1:1",
                        help=_h('topology'))
    parser.add_argument("--silent-mode", choices=list(SILENT_MODE_CHOICES),
                        help=_h('silent_mode'))
    parser.add_argument("--severity-dedup", choices=["enable", "disable"], default="enable",
                        help=_h('severity_dedup'))
    parser.add_argument("--routing-receiver", metavar="ADDR", help=_h('routing_receiver'))
    parser.add_argument("--routing-receiver-type", default="webhook",
                        choices=["webhook", "email", "slack", "teams", "rocketchat", "pagerduty"],
                        help=_h('routing_receiver_type'))
    parser.add_argument("--routing-smarthost", metavar="HOST:PORT", help=_h('routing_smarthost'))
    parser.add_argument("--routing-group-by", metavar="LIST", help=_h('routing_group_by'))
    parser.add_argument("--routing-group-wait", metavar="DURATION", help=_h('routing_group_wait'))
    parser.add_argument("--routing-group-interval", metavar="DURATION", help=_h('routing_group_interval'))
    parser.add_argument("--routing-repeat-interval", metavar="DURATION", help=_h('routing_repeat_interval'))
    parser.add_argument("--profile", metavar="NAME", help=_h('profile'))
    _lib_input.add_input(parser, "--from-onboard", decode=ONBOARD_HINTS_DOCUMENT,
                         metavar="FILE",
                         help=_h('from_onboard'))

    args = parser.parse_args()
    if args.tenant is not None:
        _refuse_invalid_tenant_id(args.tenant)

    if args.catalog:
        print_catalog()
        sys.exit(EXIT_OK)

    if args.from_onboard is not None:  # '' is given: refused, named (#3797)
        run_from_onboard(args)
    elif args.non_interactive or (args.tenant and args.db):
        if not args.tenant or not args.db:
            print(_t('need_tenant_and_db'), file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)
        run_non_interactive(args)
    else:
        run_interactive(args.output_dir)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
