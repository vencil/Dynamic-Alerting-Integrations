#!/usr/bin/env python3
"""da-tools CLI dispatcher: route a subcommand to its tool script."""
import importlib.util
import os
import sys
import traceback
from typing import NamedTuple


# The help text's fixed parts. The command rows between them are rendered
# from COMMANDS (below), the one table the dispatcher and its help share.
_HELP_HEAD = {
    "zh": (
        "da-tools — 動態告警 CLI 工具包\n"
        "\n"
        "統一的可攜式驗證和遷移工具入口。\n"
        "為平台工程師和 SRE 設計，無需克隆完整倉庫即可驗證整合。\n"
        "\n"
        "用法:\n"
        "    da-tools <command> [options]"),
    "en": (
        "da-tools — Dynamic Alerting CLI Toolkit\n"
        "\n"
        "Unified entrypoint for portable verification and migration tools.\n"
        "Designed for Platform Engineers and SREs to validate integrations\n"
        "without cloning the full repository.\n"
        "\n"
        "Usage:\n"
        "    da-tools <command> [options]"),
}
_HELP_TAIL = {
    "zh": (
        "全域環境變數:\n"
        "    PROMETHEUS_URL    預設 Prometheus 端點 (--prometheus 的後備)\n"
        "    DA_LANG           設定 CLI 語言 (zh/en，優先於 LC_ALL/LANG)"),
    "en": (
        "Global environment variables:\n"
        "    PROMETHEUS_URL    Default Prometheus endpoint (fallback for --prometheus)\n"
        "    DA_LANG           Set CLI language (zh/en, takes precedence over LC_ALL/LANG)"),
}
_HELP_MORE = {
    "zh": (
        "看更多:\n"
        "    da-tools <command> --help    這個命令的完整參數\n"
        "    da-tools --help --all        全部命令與範例\n"
        "    PROMETHEUS_URL=<url>         Prometheus 端點，省略 --prometheus 時使用"),
    "en": (
        "More:\n"
        "    da-tools <command> --help    Every option of one command\n"
        "    da-tools --help --all        Every command, with examples\n"
        "    PROMETHEUS_URL=<url>         Prometheus endpoint, when --prometheus is omitted"),
}

# A command row: four spaces, the name, the description. The description
# column starts at 22; a name too long for it gets one space, and one of 20
# characters or more two (the help was aligned by hand before it was
# rendered, and this is the rule that hand followed). A description's
# further lines start at the same column.
_HELP_COLUMN = 22


def _help_row(name, text):
    lead = 4 + len(name)
    gap = 2 if len(name) >= 20 else max(1, _HELP_COLUMN - lead)
    first, *rest = text.split("\n")
    lines = [f"    {name}{' ' * gap}{first}"]
    lines.extend(" " * _HELP_COLUMN + line for line in rest)
    return lines


def _build_core_help_text(lang):
    """What a bare --help prints: the core commands, audience by audience
    (CORE_COMMANDS). Every command is behind `--help --all`."""
    lang = "zh" if lang == "zh" else "en"
    blocks = [_HELP_HEAD[lang]]
    for zh, en, names in CORE_COMMANDS.values():
        rows = [f"{zh}最常用:" if lang == "zh" else f"{en}, most used:"]
        for name in names:
            cmd = COMMANDS[name]
            rows.extend(_help_row(name, cmd.zh if lang == "zh" else cmd.en))
        blocks.append("\n".join(rows))
    blocks.append(_HELP_MORE[lang])
    return "\n\n".join(blocks)


def _build_help_text(lang):
    """The full help text in *lang* ('zh' or 'en'; anything else reads as 'en'),
    its command rows rendered from COMMANDS stage by stage (STAGES)."""
    lang = "zh" if lang == "zh" else "en"
    blocks = [_HELP_HEAD[lang]]
    for stage, (name, zh, en) in STAGES.items():
        rows = [f"{name} — {zh if lang == 'zh' else en}:"]
        for cmd_name, cmd in COMMANDS.items():
            if cmd.stage == stage:
                rows.extend(_help_row(cmd_name, cmd.zh if lang == "zh" else cmd.en))
        blocks.append("\n".join(rows))
    blocks.append(_HELP_TAIL[lang])
    return "\n\n".join(blocks)


# Mirrors the scripts/tools/_lib_* detect_cli_lang (zero-import, see
# EXIT_CALLER_ERROR below); tests/shared/test_entrypoint_copies.py pins the two.
def detect_cli_lang():
    """Detect CLI language from LANG/LC_ALL/DA_LANG environment variable.

    Returns 'zh' or 'en'. Default: 'en'.
    """
    for var in ('DA_LANG', 'LC_ALL', 'LANG'):
        val = os.environ.get(var, '')
        if val.startswith('zh'):
            return 'zh'
        if val.startswith('en'):
            return 'en'
    return 'en'


# realpath, not abspath: the image puts a /usr/local/bin/da-tools SYMLINK to
# this file on PATH, and every GitLab job `da-tools init --ci gitlab` emits
# clears the image ENTRYPOINT and calls `da-tools <cmd>` through it. abspath
# keeps the link's directory, where no tool lives, so every such job exited 2
# (issue 1444; measured on a real runner).
TOOLS_DIR = os.path.dirname(os.path.realpath(__file__))
_LANG = detect_cli_lang()

# Exit code for "the dispatcher itself could not do its job": unknown
# subcommand, or COMMAND_MAP points at a script the image does not ship.
# Mirrors scripts/tools/_lib_exitcodes.EXIT_CALLER_ERROR (the 0/1/2 SSOT)
# as a literal on purpose: entrypoint.py is contractually zero-import from
# _lib_* (see _configure_std_utf8) — a raw local-dev run has only this dir
# on sys.path, so importing the SSOT would break the escape hatch itself.
# Never 1: that is EXIT_VIOLATION ("tool ran and found something"), and a
# mistyped subcommand / an image whose tag moved past the subcommand must
# not be indistinguishable from a finding with an empty report (#1406).
EXIT_CALLER_ERROR = 2


def _t(zh, en):
    """Pick the language variant of a message based on the detected CLI lang.

    Reads the module-level _LANG at call time (not bound as a default arg),
    so tests can monkeypatch entrypoint._LANG to exercise the zh path. Both
    arguments are evaluated eagerly by the caller — only pass side-effect-free
    strings (today every call site interpolates a plain command/script name).
    """
    return zh if _LANG == 'zh' else en

# Local-dev fallback search paths (relative to repo root).
# Docker image (build.sh) assembles all scripts flat into TOOLS_DIR,
# so the first lookup hits. Local dev (running entrypoint.py from
# components/da-tools/app/ in the checkout) needs to find scripts at
# their canonical source locations.
_LOCAL_SOURCE_DIRS = (
    "scripts/tools/ops",
    "scripts/tools/dx",
    "scripts/tools",
)


# Where this file sits in a checkout. Its root is the directory holding it.
_APP_PARTS = ("components", "da-tools", "app")


def _find_repo_root(start_dir):
    """The root of the tree this file sits in, by structure (#2852).

    In a checkout `start_dir` is `<root>/components/da-tools/app`, so the root
    is three levels up — in a clone, a worktree, a `git archive` tarball and a
    vendored copy alike, `.git` or not. Anywhere else (the image's flat
    `/opt/da-tools`) there is no repo tree: returns None.

    ⛔ Not "the nearest ancestor with a `.git`": a copy with none of its own,
    nested in another project, then ran THAT project's
    `scripts/tools/ops/<tool>.py`. Same intent as
    `_lib_compat.find_project_root` (this module imports no `_lib_*`), but
    keyed on this file's own position: that one looks for the innermost
    enclosing `scripts/tools`, which this file is never under.
    """
    cur = os.path.abspath(start_dir)
    parts = []
    for _ in _APP_PARTS:
        cur, name = os.path.split(cur)
        parts.append(name)
    if tuple(reversed(parts)) != _APP_PARTS:
        return None
    return cur


def _resolve_script_path(script_name):
    """Resolve `script_name` to an existing file path, with local-dev fallback.

    Docker image path: TOOLS_DIR/script_name (assembled flat by build.sh).
    Local dev fallback: search _LOCAL_SOURCE_DIRS under the repo root, in
    the declared order. If the same basename exists in multiple source
    dirs (unlikely by project convention but not impossible), the
    first match wins — `ops/` is the most populous canonical dir, so
    it's first, then `dx/`, then `scripts/tools/` root.

    Defensively basenames `script_name` before joining so a hypothetical
    future caller passing a path-with-separator value can't escape the
    intended search roots. Today all values come from the hardcoded
    `COMMAND_MAP` so script_name is always a bare filename, but the
    guard keeps the helper safe for re-use.

    Returns (resolved_path or None, searched_paths list).
    """
    script_name = os.path.basename(script_name)
    searched = []
    primary = os.path.join(TOOLS_DIR, script_name)
    searched.append(primary)
    if os.path.isfile(primary):
        return primary, searched

    repo_root = _find_repo_root(TOOLS_DIR)
    if repo_root is None:
        return None, searched

    for subdir in _LOCAL_SOURCE_DIRS:
        # _LOCAL_SOURCE_DIRS holds POSIX-separated literals ("scripts/tools/ops").
        # os.path.join keeps the embedded "/" verbatim, so on Windows the result
        # is a mixed-separator path (...\repo\scripts/tools/ops\script.py). It
        # still resolves (Windows accepts "/"), but leaks an un-normalized path
        # into the return value and the "Searched paths" diagnostic. normpath
        # collapses to the native separator here and is a no-op on POSIX.
        candidate = os.path.normpath(os.path.join(repo_root, subdir, script_name))
        searched.append(candidate)
        if os.path.isfile(candidate):
            return candidate, searched

    return None, searched

class Cmd(NamedTuple):
    """One da-tools subcommand: the script it runs, its journey stage (a key
    of STAGES) and its help line in each language (further lines after "\n")."""
    script: str
    stage: str
    zh: str
    en: str


# ⛔ THE table of subcommands. COMMAND_MAP (what the dispatcher runs) and the
# help text are both derived from it, and the lints read it with ast
# (scripts/tools/lint/_lint_helpers.parse_command_table_text): keep every
# value a literal. The image's file list is computed from it as well
# (scripts/tools/lint/_shipped_set.py), so adding a row here is all a new
# command needs to be shipped.
#
# STAGES is the one grouping of the commands: the customer journey, in order.
# Each is (name, what you do there in zh, in en). The help lists the commands
# stage by stage, and scripts/tools/dx/generate_datools_command_docs.py renders
# the same grouping into components/da-tools/README.md §4 and orders the
# command sections of docs/cli-reference{,.en}.md by it (its --check runs in
# pre-commit). A stage says where in the journey a command is used, not what
# it reaches: what a command needs (Prometheus, kubectl, files only) depends on
# its mode and is in its own --help.
STAGES = {
    'discover': ('Discover',
        '認識客戶現有環境，盤點待遷移範圍',
        'Survey the existing setup and scope the migration'),
    'onboard': ('Onboard',
        '建立新租戶、bootstrap CI/CD',
        'Create tenants and bootstrap CI/CD'),
    'validate': ('Validate',
        'commit／PR 前驗 schema、路由、基數、政策',
        'Check schema, routing, cardinality and policy before a commit or PR'),
    'cutover': ('Cutover',
        '影子監控 → 正式切換',
        'Shadow Monitoring, then the cutover'),
    'operate': ('Operate',
        '日常健康檢查、噪音治理、容量預測',
        'Day-2 health checks, alert noise, capacity forecasts'),
    'tune': ('Tune',
        '觀測 baseline、推薦閾值、改 conf.d',
        'Observe baselines, recommend thresholds, edit conf.d'),
    'gitops': ('GitOps',
        '產生合併後的 Alertmanager 設定、快照比對',
        'Generate the merged Alertmanager config, snapshot and compare'),
    'migrate': ('Migrate',
        'ConfigMap → Operator CRD、edge／central 拆分',
        'ConfigMap to Operator CRDs, edge/central split'),
    'decommission': ('Decommission',
        '下架租戶、棄用指標',
        'Offboard tenants, retire metrics'),
    'bridge': ('Bridge',
        '整合外部 Alertmanager／Federation／通知',
        'Integrate an external Alertmanager, federation, notifications'),
}

COMMANDS = {
    # ── Discover ────────────────────────────────────────────────────
    'blind-spot': Cmd('blind_spot_discovery.py', 'discover',
        '掃描叢集目標並查找未監控實例',
        'Scan cluster targets and find unmonitored instances'),
    'onboard': Cmd('onboard_platform.py', 'discover',
        '分析現有 Alertmanager/Prometheus 配置以供遷移',
        'Analyze existing Alertmanager/Prometheus configs for migration'),
    # PromRule parser: wraps the da-parser Go binary; see
    # scripts/tools/ops/parser_dispatch.py.
    'parser': Cmd('parser_dispatch.py', 'discover',
        '解析 PrometheusRule YAML，輸出 JSON ParseResult；\n可選 strict-PromQL 相容性檢查 (anti-vendor-lock-in)。\n子命令: import / allowlist',
        'Parse PrometheusRule YAML to JSON ParseResult;\noptional strict-PromQL portability check\n(anti-vendor-lock-in). Subcommands: import / allowlist'),
    # ── Onboard ─────────────────────────────────────────────────────
    'migrate': Cmd('migrate_rule.py', 'onboard',
        '一個租戶的傳統規則原樣遷移成 migrated 規則\n(語法樹注入租戶隔離，加 owner／expiry)',
        "Migrate one tenant's legacy rules as-is\n(tenant isolation injected, with owner/expiry)"),
    'scaffold': Cmd('scaffold_tenant.py', 'onboard',
        '互動式生成租戶配置',
        'Generate tenant configuration interactively'),
    'grafana-import': Cmd('grafana_import.py', 'onboard',
        'Grafana Dashboard JSON 匯入',
        'Grafana Dashboard JSON import'),
    'init': Cmd('init_project.py', 'onboard',
        '在客戶 repo 初始化 Dynamic Alerting 整合骨架 (CI/CD + conf.d + Kustomize)',
        'Bootstrap Dynamic Alerting integration in your repo (CI/CD + conf.d + Kustomize)'),
    # ── Validate ────────────────────────────────────────────────────
    'lint': Cmd('lint_custom_rules.py', 'validate',
        '針對治理禁止列表驗證自訂規則',
        'Validate custom rules against governance deny-list'),
    'analyze-gaps': Cmd('analyze_rule_pack_gaps.py', 'validate',
        'Rule Pack 間隙分析 (用於自訂規則)',
        'Rule Pack gap analysis for custom rules'),
    'validate-config': Cmd('validate_config.py', 'validate',
        '一站式配置驗證 (YAML + schema + routing + policy)',
        'One-stop config validation (YAML + schema + routing + policy)'),
    'config-diff': Cmd('config_diff.py', 'validate',
        'GitOps PR 審查的目錄級配置差異',
        'Directory-level config diff for GitOps PR review'),
    'drift-detect': Cmd('drift_detect.py', 'validate',
        '跨叢集配置漂移偵測 (目錄級 SHA-256 比對)',
        'Cross-cluster config drift detection (directory-level SHA-256)'),
    'evaluate-policy': Cmd('policy_engine.py', 'validate',
        'Policy-as-Code 策略評估 (宣告式 DSL)',
        'Policy-as-Code evaluation (declarative DSL)'),
    'opa-evaluate': Cmd('policy_opa_bridge.py', 'validate',
        'OPA Rego 策略評估橋接 (OPA 整合)',
        'OPA Rego policy evaluation bridge (OPA integration)'),
    # Dangling Defaults Guard: wraps the da-guard Go binary; see
    # scripts/tools/ops/guard_dispatch.py.
    'guard': Cmd('guard_dispatch.py', 'validate',
        '驗證 conf.d/ 樹是否安全 (schema + cardinality；路由交給 generate-routes)\n子命令: defaults-impact / served-values / effective / confd-split',
        'Validate a conf.d/ tree (schema + cardinality; routing: generate-routes)\nSubcommands: defaults-impact / served-values / effective / confd-split'),
    # ── Cutover ─────────────────────────────────────────────────────
    'validate': Cmd('validate_migration.py', 'cutover',
        '比對 legacy 與 migrated 規則的告警集合 (影子監控)',
        "Compare legacy vs migrated rules' alert sets (Shadow Monitoring)"),
    'backtest': Cmd('backtest_threshold.py', 'cutover',
        '根據歷史資料回測閾值變更',
        'Backtest threshold changes against historical data'),
    'cutover': Cmd('cutover_tenant.py', 'cutover',
        '一鍵影子監控轉換 (§7.1 所有步驟)',
        'One-command Shadow Monitoring cutover (§7.1 all steps)'),
    'shadow-verify': Cmd('shadow_verify.py', 'cutover',
        'Shadow Monitoring 雙軌比對驗證',
        'Shadow Monitoring dual-rail comparison'),
    'verify-shared-rules': Cmd('verify_shared_rules.py', 'cutover',
        '離線比對共用告警規則與原本各租戶的規則',
        'Compare the shared alert rules with the per-tenant originals, offline'),
    # ── Operate ─────────────────────────────────────────────────────
    'check-alert': Cmd('check_alert.py', 'operate',
        '查詢租戶的告警觸發狀態',
        'Query alert firing status for a tenant'),
    'diagnose': Cmd('diagnose.py', 'operate',
        '租戶健康檢查 (配置 + 指標 + 告警狀態)',
        'Tenant health check (config + metric + alert status)'),
    'batch-diagnose': Cmd('batch_diagnose.py', 'operate',
        '多租戶並行健康報告 (轉換後)',
        'Multi-tenant parallel health report (post-cutover)'),
    'alert-quality': Cmd('alert_quality.py', 'operate',
        '警報品質評估 (震盪/閒置/延遲分析)',
        'Alert quality scoring (noise/stale/latency)'),
    'alert-correlate': Cmd('alert_correlate.py', 'operate',
        '告警關聯分析 (時間窗口聚類 + 根因推斷)',
        'Alert correlation analysis (time-window clustering + root cause)'),
    'cardinality-forecast': Cmd('cardinality_forecasting.py', 'operate',
        '基數預測 (線性回歸趨勢分析)',
        'Cardinality forecasting (linear regression trend)'),
    # ── Tune ────────────────────────────────────────────────────────
    'baseline': Cmd('baseline_discovery.py', 'tune',
        '觀察指標並建議閾值',
        'Observe metrics and recommend thresholds'),
    'patch-config': Cmd('patch_config.py', 'tune',
        '修補本機 conf.d 的租戶閾值 (含 --diff 預覽)',
        "Patch a tenant's threshold in a local conf.d (with --diff preview)"),
    'threshold-recommend': Cmd('threshold_recommend.py', 'tune',
        '閾值推薦引擎 (基於歷史 P50/P95/P99)',
        'Threshold recommendation engine (historical P50/P95/P99)'),
    # #656 — governance gate over threshold-recommend: gate on rot magnitude +
    # confidence and report the rotten thresholds. Read-only: the write path
    # (--apply, PRs via tenant-api) was removed by ADR-305 §4.
    'threshold-govern': Cmd('threshold_govern.py', 'tune',
        '閾值治理報告 — 推薦→過濾→列出該調的腐敗閾值（唯讀，不寫入；#656）',
        'Threshold governance report — recommend→gate→list rotten thresholds (read-only; #656)'),
    'explain-route': Cmd('explain_route.py', 'tune',
        '路由合併管線除錯器 (四層展開 + 設定檔擴展)',
        'Routing merge pipeline debugger (four-layer expansion + profile)'),
    # #3016 — ADR-205 §9: per tenant and key, where it comes from,
    # who reads it, the shared verdict and what a `disable` does; --assert.
    'explain-keys': Cmd('explain_keys.py', 'tune',
        '逐鍵列出來源、讀取端、判決與 disable 的作用；--assert 對照預期結果 (ADR-205 §9)',
        'Per key: source, readers, verdict, what a disable does; --assert checks it (ADR-205 §9)'),
    # ── GitOps ──────────────────────────────────────────────────────
    'generate-routes': Cmd('generate_alertmanager_routes.py', 'gitops',
        '租戶 YAML → route/receiver/inhibit 合併進 Alertmanager 設定',
        'Tenant YAML → route/receiver/inhibit merged into Alertmanager config'),
    'config-history': Cmd('config_history.py', 'gitops',
        '配置快照與歷史追蹤 (snapshot / log / diff / show)',
        'Config snapshot & history tracker (snapshot / log / diff / show)'),
    'gitops-check': Cmd('gitops_check.py', 'gitops',
        'conf.d 本機結構檢查 (local)',
        'Local conf.d structure check (local)'),
    # Migration State reconciliation.
    # Replaces manual jq workflow for schema_version drift + manifest drift.
    'state-reconcile': Cmd('state_reconcile.py', 'gitops',
        '遷移狀態目錄聲明式一致化 (.da/state/ schema 驗證 + .da/manifest.json 重建)',
        'Migration state directory declarative reconciliation (.da/state/ schema + .da/manifest.json rebuild)'),
    # #2901 — ADR-203 §3 generator container: a long-running service that
    # judges conf.d writes for tenant-api over a Unix socket.
    'generator-service': Cmd('generator_service.py', 'gitops',
        '產生器容器的服務：經 Unix socket 判定寫入後的 conf.d 能否通過 generate-routes --validate --strict (ADR-203 §3)',
        'Generator container service: judge a conf.d plus writes with generate-routes --validate --strict over a Unix socket (ADR-203 §3)'),
    # #4225 — ADR-105 §3: a conf.d's `_custom_alerts` compiled into
    # a rule pack through `da-guard compile-custom-alerts`. Outside this
    # repository --config-dir and --out are both required.
    'compile-custom-alerts': Cmd('compile_custom_alerts.py', 'gitops',
        '把 conf.d 的 _custom_alerts 編譯成規則包（--config-dir、--out；--check 比對既有規則包）',
        "Compile a conf.d's _custom_alerts into a rule pack (--config-dir, --out; --check compares an existing pack)"),
    # Confirms a config rollback: docs/integration/upgrade-and-rollback.md.
    'tenant-verify': Cmd('tenant_verify.py', 'gitops',
        '列印 tenant 的 effective config + merged_hash；\n`--expect-merged-hash` 與快照比對 (rollback checklist)\n`--all --json` 拍 pre-base snapshot 給 rollback 後 diff',
        'Print tenant effective config + merged_hash;\n`--expect-merged-hash` compares against a snapshot\n(rollback checklist).\n`--all --json` snapshots pre-base state for diffing\nafter rollback.'),
    # ── Migrate ─────────────────────────────────────────────────────
    # Rule Pack version diff.
    # Mechanical comparison of two Rule Pack YAML versions for upgrade audits.
    'rule-pack-diff': Cmd('rule_pack_diff.py', 'migrate',
        'Rule Pack 兩版本機械比對 (added / removed / breaking label schema)',
        'Mechanical diff between two Rule Pack versions (added / removed / breaking label schema)'),
    # Alertmanager silence drift auditor.
    # Offline check: silences JSON dump + rule pack source → list orphan silences.
    'silencer-drift-check': Cmd('silencer_drift_check.py', 'migrate',
        'AM silence 對 v2 rule pack 漂移偵測 (offline，吃 amtool silence query -o json)',
        'AM silence drift audit against v2 rule pack (offline, eats amtool silence query -o json)'),
    'operator-generate': Cmd('operator_generate.py', 'migrate',
        '產出 PrometheusRule / ServiceMonitor CRD YAML（Alertmanager 路由改用 generate-routes → configSecret）',
        'Generate PrometheusRule / ServiceMonitor CRD YAML (Alertmanager routing: generate-routes → configSecret)'),
    'operator-check': Cmd('operator_check.py', 'migrate',
        '驗證 Operator CRD 部署狀態 (逐項檢查 + 診斷報告)',
        'Validate Operator CRD deployment status (checks + diagnostic report)'),
    # #747 — read-only Git rule-packs ↔ Prometheus runtime reconciliation.
    # Detect-only (the runtime leg #711/#714 PR-gates don't cover); rejects
    # self-healing / a standing controller. See the docstring of runtime_audit.py.
    'runtime-audit': Cmd('runtime_audit.py', 'migrate',
        'Git rule-packs ↔ Prometheus runtime 唯讀對帳 (#747；MISSING/UNHEALTHY/ORPHAN)',
        'Read-only Git rule-packs ↔ Prometheus runtime reconciliation (#747; MISSING/UNHEALTHY/ORPHAN)'),
    'migrate-to-operator': Cmd('migrate_to_operator.py', 'migrate',
        'ConfigMap 格式遷移至 Operator 原生 CRD (含遷移清單與預檢)',
        'Migrate ConfigMap format to Operator native CRD (migration checklist + pre-check)'),
    # #1560 ⑤-a — receiver credentials written out in conf.d → Secret
    # references + Secret manifests + rotation list (report only).
    'migrate-credentials': Cmd('migrate_credentials.py', 'migrate',
        '找出 conf.d 裡明文的 receiver 憑證：改寫成 Secret 參照、產出 Secret 清單與待輪替清單 (#1560，只報告)',
        'Find receiver credentials written out in conf.d: rewrite as Secret references, Secret manifests, rotation list (#1560, report only)'),
    'rule-pack-split': Cmd('generate_rule_pack_split.py', 'migrate',
        'Rule Pack 分層拆分 (edge Part 1 + central Part 2+3)',
        'Rule Pack stratification (edge Part 1 + central Parts 2+3)'),
    # ── Decommission ────────────────────────────────────────────────
    'offboard': Cmd('offboard_tenant.py', 'decommission',
        '租戶配置預檢和移除',
        'Pre-check and remove a tenant configuration'),
    'deprecate': Cmd('deprecate_rule.py', 'decommission',
        '下架指標：從設定中刪除其 key',
        'Deprecate metrics: delete their keys from the config'),
    'migrate-builtin-defaults': Cmd('migrate_builtin_defaults.py', 'decommission',
        '刪除平台內建閾值的複製品（#3832）',
        "Remove copies of the platform's built-in thresholds (#3832)"),
    # ── Bridge ──────────────────────────────────────────────────────
    'test-notification': Cmd('notification_tester.py', 'bridge',
        '多通道通知連通性測試 (驗證 receiver 可達性)',
        'Multi-channel notification connectivity testing'),
    'byo-check': Cmd('byo_check.py', 'bridge',
        'BYO Alertmanager 整合前檢 (端點 + 配置驗證)',
        'BYO Alertmanager pre-integration check (endpoint + config)'),
    'federation-check': Cmd('federation_check.py', 'bridge',
        'Prometheus Federation 健康檢查',
        'Prometheus Federation health check'),
    # Tenant federation (ADR-404 §Token) — RS256 signing-key generation /
    # rotation; see scripts/tools/ops/federation_keygen.py.
    'fed-key': Cmd('federation_keygen.py', 'bridge',
        '產生 / 輪替 federation JWT 簽章金鑰 (ADR-404 §Token)',
        'Generate / rotate the federation JWT signing keypair (ADR-404 §Token)'),
}

# The commands a bare `da-tools --help` lists, per audience: (name in zh, name
# in en, commands in the order they are met). Every other command is an
# advanced one, listed by `--help --all`. Literal, like COMMANDS: README §4 is
# generated from it and check_cli_coverage.py checks it. ⛔ An audience keeps 5
# to 8 commands, so a new command is an advanced one unless it replaces one
# here; before adding any, see whether an option of an existing command does.
CORE_COMMANDS = {
    'tenant': ('租戶', 'Tenant', (
        'validate-config', 'check-alert', 'explain-route', 'baseline',
        'backtest', 'alert-quality')),
    'platform': ('平台', 'Platform', (
        'init', 'onboard', 'scaffold', 'validate-config', 'guard',
        'config-diff', 'generate-routes', 'offboard')),
}

# Subcommand → script filename, as the dispatcher runs it.
COMMAND_MAP = {name: cmd.script for name, cmd in COMMANDS.items()}

# $PROMETHEUS_URL is the tool's business, not the dispatcher's (#3528): a
# tool whose `--prometheus` may be left out declares it with
# `_lib_io.add_prometheus_arg` (the action carries `env_fallback =
# "PROMETHEUS_URL"`) and reads the env through `_lib_io.prometheus_url` where
# it queries, judging it there. The dispatcher appends nothing: it used to
# append `--prometheus $PROMETHEUS_URL`, which made argparse refuse an
# unusable env on every run — paths that never query Prometheus included.


# Usage examples shown after the help text. These command lines are
# language-agnostic (no translatable prose), so they live in a single
# source of truth rather than being duplicated per language — the old
# zh/en branches held byte-identical copies, an unguarded drift risk.
# The 2-space indent is re-added at print time.
_USAGE_EXAMPLES = (
    "da-tools check-alert MariaDBHighConnections db-a --prometheus http://prometheus:9090",
    "da-tools baseline --tenant db-a --prometheus http://prometheus:9090",
    "da-tools validate --mapping .migration/mapping/<tenant>.yaml --prometheus http://prometheus:9090",
    "da-tools migrate legacy-rules.yml --tenant db-a --owner team-db --expiry 2099-12-31 --dry-run",
    "da-tools scaffold --tenant db-c --db mariadb,redis --non-interactive",
    "da-tools lint /path/to/custom-rules/ --ci",
    "da-tools onboard --alertmanager-config alertmanager.yaml --tenant-label organization",
    "da-tools validate-config --config-dir conf.d/",
    "da-tools init --ci both --tenants db-a,db-b --rule-packs mariadb,redis",
)

# Per-language labels/descriptions for the usage footer. Values are
# tuples (examples_label, env_label, prometheus_url_line, da_lang_line).
_USAGE_LABELS = {
    "zh": ("範例:", "環境變數:",
           "  PROMETHEUS_URL   Prometheus 預設端點 (未指定 --prometheus 時使用)",
           "  DA_LANG          設定 CLI 語言 (zh/en)"),
    "en": ("Examples:", "Environment:",
           "  PROMETHEUS_URL   Default Prometheus endpoint (used when --prometheus is omitted)",
           "  DA_LANG          Set CLI language (zh/en)"),
}


def print_usage(show_all=False):
    """Print the help in the detected language: the core commands, or with
    *show_all* every command, the examples and the environment."""
    try:
        if not show_all:
            print(_build_core_help_text(_LANG))
            _exit_flushed(0)
        print(_build_help_text(_LANG))
        print()
        examples_label, env_label, env_prom, env_lang = \
            _USAGE_LABELS["zh"] if _LANG == "zh" else _USAGE_LABELS["en"]
        print(examples_label)
        for example in _USAGE_EXAMPLES:
            print(f"  {example}")
        print()
        print(env_label)
        print(env_prom)
        print(env_lang)
    except OSError as exc:
        _exit_stdout_failed(exc)
    _exit_flushed(0)


# Mirrors scripts/tools/_lib_exitcodes._to_null (zero-import, see
# EXIT_CALLER_ERROR above); tests/shared/test_entrypoint_copies.py pins the two.
def _to_null(stream):
    """Point *stream*'s fd at the null device (best effort). A closed fd is
    the lowest free one, which ``os.open`` may hand back: keep it then."""
    try:
        fd = stream.fileno()
        devnull = os.open(os.devnull, os.O_WRONLY)
        if devnull != fd:
            os.dup2(devnull, fd)
            os.close(devnull)
    except Exception:  # noqa: BLE001 — best effort
        pass


def _silence_stderr():
    """Point stderr's fd at the null device (best effort), so what
    sys.stderr still buffers after a failed write is dropped there: the
    interpreter's own last flush would fail on it and turn the exit code
    into 120 (#3821)."""
    _to_null(sys.stderr)


def _to_stderr(*lines):
    """Print the dispatcher's own *lines* to stderr — best effort (#3821).

    A write that fails (the reader left: EPIPE; `2>/dev/full`: ENOSPC)
    loses the text, not the exit code: the rest is dropped and stderr's fd
    goes to the null device, so neither an exception (rc 1) nor the
    interpreter's failing last flush (rc 120) replaces the code the caller
    exits with. The same rule _lib_exitcodes gives a tool (#3599), inline
    because this module is zero-import from _lib_* (see EXIT_CALLER_ERROR).
    """
    try:
        for line in lines:
            print(line, file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001 — the exit code still says it
        _silence_stderr()


def _exit_caller_error(*lines):
    """Report *lines* on stderr (best effort) and exit EXIT_CALLER_ERROR."""
    _to_stderr(*lines)
    sys.exit(EXIT_CALLER_ERROR)


def _exit_stdout_failed(exc):
    """stdout failed (EPIPE, ENOSPC, `>&-`'s EBADF): one stderr line and
    EXIT_CALLER_ERROR, never 0 — the exit _lib_exitcodes gives a tool
    (#3124, #3558). stdout's fd goes to the null device first, so what it
    still buffers cannot fail the interpreter's own last flush (rc 120)."""
    _to_null(sys.stdout)
    _exit_caller_error(f"ERROR: cannot write to stdout: {exc.strerror or exc}")


def _exit_flushed(code):
    """Exit with *code* once stdout took all of it (gnulib close_stdout)."""
    try:
        sys.stdout.flush()
    except OSError as exc:
        _exit_stdout_failed(exc)
    sys.exit(code)


def run_tool(script_name, args):
    """Load and execute a tool script by rewriting sys.argv."""
    script_path, searched = _resolve_script_path(script_name)

    if script_path is None:
        _exit_caller_error(
            _t(f"錯誤: 找不到工具腳本 {script_name}",
               f"Error: Tool script not found: {script_name}"),
            _t("已搜尋以下路徑：", "Searched paths:"),
            *(f"  {path}" for path in searched))

    # Rewrite sys.argv so argparse in each tool sees correct arguments
    sys.argv = [script_name] + args

    # Load and execute the script as __main__
    spec = importlib.util.spec_from_file_location("__main__", script_path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001 — last line of defence (#3090)
        # SystemExit / KeyboardInterrupt are not Exception: a tool's own
        # sys.exit(N) still passes through unchanged (#1406), and Ctrl-C
        # keeps the interpreter's handling.
        _exit_on_tool_crash(exc)


# Mirrors scripts/tools/_lib_exitcodes.crash_message (zero-import, see
# EXIT_CALLER_ERROR above); tests/shared/test_entrypoint_copies.py pins the two.
_CRASH_MESSAGE_MAX = 500


def _crash_message(exc):
    try:
        text = str(exc)
    except Exception:  # noqa: BLE001 — a broken __str__ must not hide the crash
        text = "(unprintable message)"
    text = " ".join(text.split()) or "(no message)"
    if len(text) > _CRASH_MESSAGE_MAX:
        text = text[:_CRASH_MESSAGE_MAX] + "..."
    return f"ERROR: unexpected internal error ({type(exc).__name__}): {text}"


# Mirrors scripts/tools/_lib_exitcodes.crash_exit_code_from_env (#3092; zero-
# import, as above): test suites set it so a crash cannot pass for a named
# rc 2. tests/shared/test_entrypoint_copies.py pins the two together.
TEST_CRASH_EXIT_CODE_ENV = "DA_TEST_CRASH_EXIT_CODE"


def _crash_exit_code_from_env():
    raw = os.environ.get(TEST_CRASH_EXIT_CODE_ENV)
    if raw is None or not (raw.isascii() and raw.isdigit()):
        return None
    code = int(raw)
    return code if 3 <= code <= 255 else None


def _exit_on_tool_crash(exc):
    """A tool raised an uncaught Exception: report it and exit, never rc 1.

    The tool's crash code wins: if it loaded _lib_exitcodes (looked up in
    sys.modules, not imported — this module stays zero-import), that
    module's exit_on_crash reports and exits with whatever the tool set via
    set_crash_exit_code (none does since #3393). Otherwise print the same
    traceback + ERROR line here and exit EXIT_CALLER_ERROR — or, under a
    test suite, the code DA_TEST_CRASH_EXIT_CODE names (#3092).
    """
    lib = sys.modules.get("_lib_exitcodes")
    handler = getattr(lib, "exit_on_crash", None)
    if callable(handler):
        handler(exc)
    try:
        sys.stdout.flush()
    except Exception:  # noqa: BLE001
        pass
    try:
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    except Exception:  # noqa: BLE001 — stderr failed: _to_stderr's rule (#3821)
        _silence_stderr()
    else:
        _to_stderr(_crash_message(exc))
    override = _crash_exit_code_from_env()
    sys.exit(EXIT_CALLER_ERROR if override is None else override)


def _print_version(tools_dir=None):
    """Print the da-tools version (or a dev fallback) and exit.

    tools_dir defaults to the module-level TOOLS_DIR but is resolved in the
    body (not bound as a default arg) so tests can pass a temp dir to cover
    the missing-VERSION dev fallback without monkeypatching a frozen global.
    """
    tools_dir = tools_dir or TOOLS_DIR
    version_file = os.path.join(tools_dir, "VERSION")
    if os.path.isfile(version_file):
        # A VERSION that is there but cannot be read (permissions, not UTF-8)
        # is the dispatcher not doing its job: EXIT_CALLER_ERROR with one
        # line, as for an unknown command — it was a traceback at rc 1.
        try:
            with open(version_file, encoding="utf-8") as f:
                text = f"da-tools {f.read().strip()}"
        except (OSError, UnicodeDecodeError) as exc:
            _exit_caller_error(_t(f"錯誤: 無法讀取 {version_file}: {exc}",
                                  f"Error: cannot read {version_file}: {exc}"))
    else:
        text = "da-tools (dev)"
    try:
        print(text)
    except OSError as exc:
        _exit_stdout_failed(exc)
    _exit_flushed(0)


# Mirrors scripts/tools/_lib_exitcodes.sanitize_std_fds byte for byte (zero-
# import, as above; #3558); tests/shared/test_entrypoint_copies.py pins the two.
def sanitize_std_fds():
    """Give each closed fd 0, 1, 2 the null device, read-only (#3558).

    As git's ``sanitize_stdfds`` and Rust's std: checked in order, so the
    null device opens at the very fd it fills (``dup2`` if not). Read-only
    for all three: reading fd 0 gets EOF, writing fd 1 or 2 fails (EBADF)
    instead of vanishing or landing in a file a later ``open()`` was handed.
    A ``sys.stdin`` the interpreter left None (fd 0 was closed at start) is
    pointed at fd 0, so ``<&-`` reads as empty input, as ``</dev/null`` does
    (#3602). A ``sys.stdout`` left None (fd 1 was closed at start) is
    pointed at fd 1, so a write fails as any stdout failure does; a None
    ``sys.stderr`` at a writable null device, so a tool's stderr line is
    neither printed on stdout (``print(file=None)``) nor a failure of its own.
    Best effort: an fd that cannot be filled is left as it was.

    ⚠️ components/da-tools/app/entrypoint.py holds a copy of this function
    (it may not import _lib_*); tests/shared/test_entrypoint_copies.py keeps
    the two AST-equal.
    """
    import os
    import sys
    filled = set()
    for fd in (0, 1, 2):
        try:
            os.fstat(fd)
            continue
        except OSError:
            pass
        try:
            null = os.open(os.devnull, os.O_RDONLY)
            if null == fd:
                os.set_inheritable(fd, True)
            else:
                os.dup2(null, fd)
                os.close(null)
            filled.add(fd)
        except OSError:
            pass
    if sys.stdin is None and 0 in filled:
        sys.stdin = sys.__stdin__ = open(  # noqa: SIM115
            0, "r", encoding="utf-8", errors="surrogateescape", closefd=False)
    if sys.stdout is None and 1 in filled:
        sys.stdout = sys.__stdout__ = open(  # noqa: SIM115
            1, "w", encoding="utf-8", errors="backslashreplace", newline="\n",
            closefd=False)
    if sys.stderr is None:
        sys.stderr = sys.__stderr__ = open(  # noqa: SIM115
            os.devnull, "w", encoding="utf-8", errors="backslashreplace", newline="\n")


def _configure_std_utf8():
    """Best-effort: make stdout/stderr tolerate non-ASCII on legacy Windows
    consoles so output doesn't crash or garble.

    The help text carries non-ASCII even in English (em dash —, arrows ↔ →,
    section sign §) and the error messages are bilingual Chinese. On a cp950 /
    cp1252 console sys.stdout defaults to errors='strict', so printing any of
    these raises UnicodeEncodeError and kills the command (e.g. `da-tools
    --help`). stderr defaults to backslashreplace (non-fatal) but renders zh
    errors as unreadable \\uXXXX escapes off a CJK locale — so reconfigure
    both streams to UTF-8.

    Inline + stdlib-only on purpose: entrypoint.py is contractually
    zero-import from _lib_*, and a raw local-dev run (`py
    components/da-tools/app/entrypoint.py`) puts only the app dir on sys.path
    — scripts/tools/_lib_compat is NOT importable there. (Same shim shape as
    scripts/tools/lint/check_cli_coverage.py.) Idempotent; a no-op under
    pytest capture, whose stream wrappers lack .reconfigure.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, OSError):
                pass


def main():
    sanitize_std_fds()  # before anything writes or opens: `>&-` is then a failing write
    _configure_std_utf8()
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print_usage(show_all="--all" in sys.argv[2:])

    command = sys.argv[1]
    args = sys.argv[2:]

    if command == "--version":
        _print_version()

    # Note: -h/--help/help is fully handled by the guard at the top of main()
    # (print_usage exits there), so no second help check is needed here.

    if command not in COMMAND_MAP:
        commands = ', '.join(sorted(COMMAND_MAP.keys()))
        _exit_caller_error(
            _t(f"錯誤: 未知命令 '{command}'",
               f"Error: Unknown command '{command}'"),
            _t(f"可用命令: {commands}",
               f"Available commands: {commands}"),
            _t("執行 'da-tools --help --all' 以查看每個命令的用途。",
               "Run 'da-tools --help --all' to see what each one does."))

    run_tool(COMMAND_MAP[command], args)


if __name__ == "__main__":
    main()
