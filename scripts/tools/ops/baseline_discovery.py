#!/usr/bin/env python3
"""baseline_discovery.py — Baseline Discovery 工具。

在負載注入環境下觀測指標，協助決定合理的閾值設定。
透過 Prometheus API 採集指標時間序列，計算統計摘要（p50/p90/p95/p99/max），
產出 CSV + 建議閾值報告。

領域邊界（Day 0 vs Day N，#719）：
  本工具是 **Day 0 / 冷啟動粗估** —— 直接查底層 raw exporter metric
  （DEFAULT_METRICS，如 mysql_global_status_threads_connected），用於新租戶
  onboarding 階段、rule-pack recording rule 尚未累積足夠歷史時，給一個粗略基準。
  **Day N / 上線後精確微調**請用 `threshold_recommend.py` —— 它查租戶閾值在
  rule-pack alert 中**實際比對**的 recording rule（同單位/拓撲），精度較高。
  ⛔ 兩者**勿合併**：資料源不同（raw exporter vs normalized recording rule）、
  時空背景不同（冷啟動 vs 穩態微調）。

用法:
  # 觀測 30 分鐘，每 30 秒採樣一次
  python3 baseline_discovery.py \
    --tenant db-a \
    --duration 1800 --interval 30 \
    --prometheus http://localhost:9090

  # 指定觀測指標（預設觀測所有已知指標）
  python3 baseline_discovery.py \
    --tenant db-a \
    --metrics connections,cpu,slow_queries \
    --prometheus http://localhost:9090

  # Dry-run：僅顯示要觀測的指標，不實際採樣
  python3 baseline_discovery.py \
    --tenant db-a --dry-run

  # 搭配負載注入使用（典型流程）：
  #   Terminal 1: ./scripts/run_load.sh --tenant db-a --type composite
  #   Terminal 2: python3 scripts/tools/ops/baseline_discovery.py --tenant db-a

需求:
  - Prometheus Query API 可達
  - 建議搭配 run_load.sh 負載注入同時使用
"""

import sys
import os
import csv
import io
import json
import time
import math
from pathlib import Path

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))

# `try_utf8_stdout`: on a legacy Windows cp950/cp936 console, emoji print as
# themselves; without it they degrade to backslash escapes (importing
# _lib_compat already sets errors="backslashreplace", so not a crash) (#489).
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))
from _lib_constants import DOCS_INSTALL_URL  # noqa: E402
from _lib_i18n import i18n_text  # noqa: E402
from _lib_io import add_prometheus_arg, prometheus_url  # noqa: E402
from _lib_validation import positive_int_seconds  # noqa: E402
# #3133: a query not answered raises QueryError, never "no sample"; the
# sample is read once, by the lib (#3213).
from _lib_prometheus import QueryError, prometheus_instant, vector_sample  # noqa: E402

import _lib_tenant_read  # noqa: E402
from _lib_metric_sources import TENANT_NAMESPACE_SET  # noqa: E402

# The query seam tests replace (the lib's raising reader).
query_prometheus = prometheus_instant
from _lib_exitcodes import EXIT_CALLER_ERROR  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_io import ensure_dir, exit_on_output_write_error, output_write, write_operator_output  # noqa: E402  (#1789, #3107, #3982)
from _lib_validation import output_dir_type  # noqa: E402  (#3982)

# 「佔上限的 %」有上界：佔 limit 的 % 到 100 就 OOMKill（memory）或被 CFS 節流（CPU），
# 佔 max_connections 的 % 到 100 就拒絕新連線（#3778）。
# 這類門檻由「多接近上限才危險」決定，是平台層的固定值（kubernetes-mixin、
# Datadog 的做法；我們的預設在 scaffold）。舊公式 p95×1.2／p99×1.5 在
# p99 ≥ 66.7 時給出 >100 的門檻，永遠不會響（issue 1196）。所以這兩項不算
# 門檻，只拿觀測值對照平台預設：預設夠用就說夠用；平時用量已頂到預設，
# 就建議放大上限（各指標的 `remedy`：limit 或 max_connections，讓 p99 落在預設的
# LIMIT_TARGET_SHARE），而不是把門檻往上推。標 `bounded` 的指標都走這條路。
LIMIT_TARGET_SHARE = 0.9
NO_LIMIT_NOTE = ("沒有設 limit（或寫成 0）的容器量不到。查的是用量 ÷ "
                 "kube_pod_container_resource_limits，init 容器與原生 sidecar 則是 "
                 "kube_pod_init_container_resource_limits，都需要 kube-state-metrics。"
                 "rule pack 對沒設 CPU limit 的容器改用佔節點的比例，baseline 不涵蓋；"
                 "memory 沒設 limit 時 rule pack 沒有用量告警。")


def _limit_query(resource: str) -> str:
    """有設上限的容器與它的上限：rule-pack-kubernetes.yaml
    `namespace_pod:container_resource_limit:max` 的原文，只取一種資源、一個租戶。
    寫成 0 的上限等於沒設；init 容器（含原生 sidecar）的上限在另一個指標（#5137）。"""
    sel = '{{resource="' + resource + '", namespace="{tenant}"}}'
    return ('(max by(namespace, pod, container, da_cluster) ('
            f'kube_pod_container_resource_limits{sel} or '
            f'kube_pod_init_container_resource_limits{sel}) > 0)')


def _exporter_read(metric, wrap=lambda s: s):
    """*metric* 在這個租戶的 exporter 上的序列，與規則包同一個讀法（_lib_tenant_read）：
    平台的 job 抓的以抓取時寫的 `tenant` 為準，其他 job 抓的看它在不在租戶的 namespace。
    規則包的後半向錄製規則要租戶；這裡直接篩 namespace（in_namespaces 換成租戶真正的
    那幾個），所以還沒載入規則包也量得到。"""
    named = f'{metric}{{{_lib_tenant_read.JOB_MATCHER}, tenant="<tenant>"}}'
    unnamed = f'{metric}{{tenant="", namespace="<tenant>"}}'
    expr = f"{wrap(named)} or {_lib_tenant_read.unshadowed(unnamed, metric, wrap)}"
    return expr.replace("{", "{{").replace("}", "}}").replace("<tenant>", "{tenant}")


#: 沒有任何序列符合：租戶沒有 namespace 時，exporter 指標只剩平台 job 抓的那一半。
_NO_NAMESPACE = 'namespace=~".^"'


# 預設觀測指標：PromQL 模板 (tenant 會被替換)
# `config_key`：建議值要寫進哪個租戶 key。先前一律拼成 `mysql_<名稱>`，其中
# mysql_memory／mysql_disk_io／mysql_slow_queries 沒有任何 rule pack 讀（issue 1196）。
# cpu／memory 對到 container_cpu／container_memory，而那兩個 key 在 rule pack
# 裡比的是「佔 limit 的 %」，所以查詢用的是 rule-pack-kubernetes.yaml
# `tenant:container_{cpu,memory}_percent:by_container` 的分子，除以它讀的
# `namespace_pod:container_resource_limit:max` 的原文（只把 namespace 換成這個租戶），取租戶內最弱的容器。仍然是原始 cAdvisor／
# kube-state-metrics 指標，不讀 recording rule——Day 0 的邊界不變（#719）。
# tests/ops/test_baseline_discovery.py 把這兩段與 rule pack 逐字比對。
DEFAULT_METRICS = {
    # connections：mysql_connection_usage_percent 比的是「佔 max_connections 的 %」
    # （#3778），查詢是 rule-pack-mariadb.yaml `tenant:mysql_connection_usage:percent`
    # 的分子分母原文（只加上租戶篩選），取租戶內最滿的 instance。
    "connections": {
        "query": (f'max(100 * ({_exporter_read("mysql_global_status_threads_connected")}) / '
                  f'(({_exporter_read("mysql_global_variables_max_connections")}) > 0))'),
        "unit": "% of max_connections",
        "description": "MariaDB connection usage % of max_connections (busiest instance)",
        "config_key": "mysql_connection_usage_percent",
        "bounded": True,
        "remedy": "調高 max_connections（或縮小應用端連線池）",
        "no_data_note": ("量不到連線使用率（查的是 threads_connected ÷ max_connections，"
                         "需要 mysqld_exporter 的 global_status 與 global_variables collector，"
                         "兩者預設開啟）。"),
    },
    "cpu": {
        "query": ('max((sum by(namespace, pod, container, da_cluster) ('
                  'rate(container_cpu_usage_seconds_total{{namespace="{tenant}", '
                  'container!="", container!="POD"}}[5m])) / '
                  + _limit_query("cpu") + ') * 100)'),
        "unit": "% of limit",
        "description": "Container CPU % of limit (weakest container)",
        "config_key": "container_cpu",
        "bounded": True,
        "remedy": "調高 limit",
        "no_data_note": NO_LIMIT_NOTE,
    },
    "slow_queries": {
        # 只查一個租戶，所以分組裡不留 tenant：兩種 job 抓的要加在一起。
        "query": ('max(sum by(da_cluster) ('
                  + _exporter_read("mysql_global_status_slow_queries", lambda s: f"rate({s}[5m])") + '))'),
        "unit": "queries/s",
        "description": "Slow queries per second (busiest cluster)",
        "config_key": "mysql_slow_queries_rate",
        "warning_only": True,  # the pack has no critical tier for it
    },
    "memory": {
        "query": ('max((sum by(namespace, pod, container, da_cluster) ('
                  'container_memory_working_set_bytes{{namespace="{tenant}", '
                  'container!="", container!="POD"}}) / '
                  + _limit_query("memory") + ') * 100)'),
        "unit": "% of limit",
        "description": "Container memory % of limit (weakest container)",
        "config_key": "container_memory",
        "bounded": True,
        "remedy": "調高 limit",
        "no_data_note": NO_LIMIT_NOTE,
    },
    "disk_io": {
        "query": ('sum(rate(container_fs_reads_bytes_total{{namespace="{tenant}", '
                  'container!="", container!="POD"}}[5m])) / 1024'),
        "unit": "KiB/s",
        "description": "Disk read throughput",
        "config_key": None,
        "no_key_reason": "no rule pack alert reads a disk read-throughput threshold",
    },
}


#: 誰的 namespace。threshold-exporter 停掉時集合是空的，改讀規則包記下的對照：
#: 資料庫規則這時也靠它（rule-pack-liveness.yaml）。
TENANT_NAMESPACES_QUERY = f"({TENANT_NAMESPACE_SET}) or on() {_lib_tenant_read.NAMESPACE_RECORD}"


def tenant_namespaces(prom, tenant):
    """(屬於 *tenant* 的 namespace, 說明或 None)。讀的是規則包用的同一個集合
    （ADR-402）；問不到就丟 ``QueryError``。集合裡沒有這個租戶時假設與 ID 同名，
    除非那個 namespace 是別的租戶的：那就是 []。"""
    owner = {r["metric"]["namespace"]: r["metric"].get("tenant")
             for r in query_prometheus(prom, TENANT_NAMESPACES_QUERY)
             if r.get("metric", {}).get("namespace")}
    mine = sorted(ns for ns, t in owner.items() if t == tenant)
    if mine:
        return mine, None
    if tenant in owner:
        return [], (f"namespace {tenant} 屬於租戶 {owner[tenant]}，而租戶 {tenant} 沒有 namespace："
                    "容器指標不觀測。請在 conf.d 根目錄 _defaults.yaml 的 namespace_tenants: 宣告")
    return [tenant], (f"查不到租戶 {tenant} 的 namespace（平台沒有這個租戶，或這個 Prometheus "
                      "沒有 threshold-exporter 的序列），假設與租戶 ID 同名")


def in_namespaces(query, tenant, namespaces):
    """*query* 裡寫成租戶同名的 namespace 換成 *namespaces*。"""
    if not namespaces:
        want = _NO_NAMESPACE
    elif len(namespaces) == 1:
        want = f'namespace="{namespaces[0]}"'
    else:
        # namespace 名稱是 DNS-1123 label，沒有正則運算子。
        want = f'namespace=~"{"|".join(namespaces)}"'
    return query.replace(f'namespace="{tenant}"', want)


def platform_default(key):
    """平台對 ``key`` 的預設值，取自 scaffold_tenant.RULE_PACKS（registry 由它生成；
    映像與 repo 佈局都有這支）。只有讀取端內建平台值的鍵（``arming: default``）
    才有；其餘的鍵內建為 off（#4163），回 None，讀不到也回 None。"""
    try:
        import scaffold_tenant
        from _rule_packs_generated import BUILTIN_DEFAULT_KEYS
    except ImportError:
        return None
    if key not in BUILTIN_DEFAULT_KEYS:
        return None
    for pack in scaffold_tenant.RULE_PACKS.values():
        entry = (pack.get("thresholds") or {}).get(key)
        if isinstance(entry, dict) and "value" in entry:
            return entry["value"]
    return None


def percent_verdict(stats, key, remedy="調高 limit"):
    """對照平台預設的判定：(一行摘要, 是否需要放大上限, 上限倍數或 None)。
    ``remedy`` 是放大哪個上限（DEFAULT_METRICS 各指標的 ``remedy``）。"""
    default = platform_default(key)
    if default is None:
        return f"{key} 的平台預設讀不到，無法對照", False, None
    p99 = stats["p99"]
    if p99 < default:
        return (f"{key} 平台預設 {default}% 可用（p99 = {p99:.2f}%），不需覆寫", False, None)
    factor = p99 / (default * LIMIT_TARGET_SHARE)
    return (f"{key} 平台預設 {default}% 太緊：平時 p99 = {p99:.2f}% 已達預設，照預設會常響。"
            f"請先{remedy}（約 ×{factor:.2f}，讓 p99 落在預設的 "
            f"{int(LIMIT_TARGET_SHARE * 100)}%），不要把門檻往上推", True, factor)


def extract_scalar(results):
    """The first row's sample of an instant answer (``prometheus_instant``
    rows), or None: no row, a histogram-only row, or a non-finite value."""
    if not results:
        return None
    val = vector_sample(results[0])
    if val is None or math.isnan(val) or math.isinf(val):
        return None
    return val


def non_finite_answer(results):
    """Whether an instant answer's first row has a sample that is NaN /
    ±Inf (#4618): `extract_scalar` reads it as None, as it reads no row —
    but the series is there, and what it says is not a number."""
    if not results:
        return False
    val = vector_sample(results[0])
    return val is not None and not math.isfinite(val)


def percentile(sorted_values, p):
    """Calculate percentile from sorted list."""
    if not sorted_values:
        return None
    k = (len(sorted_values) - 1) * (p / 100.0)
    f = int(k)
    c = f + 1
    if c >= len(sorted_values):
        return sorted_values[-1]
    return sorted_values[f] + (k - f) * (sorted_values[c] - sorted_values[f])


def compute_stats(samples):
    """Compute statistics from sample list."""
    valid = [s for s in samples if s is not None]
    if not valid:
        return {
            "count": 0, "min": None, "max": None,
            "avg": None, "p50": None, "p90": None, "p95": None, "p99": None,
        }

    sorted_vals = sorted(valid)
    return {
        "count": len(valid),
        "min": sorted_vals[0],
        "max": sorted_vals[-1],
        "avg": sum(valid) / len(valid),
        "p50": percentile(sorted_vals, 50),
        "p90": percentile(sorted_vals, 90),
        "p95": percentile(sorted_vals, 95),
        "p99": percentile(sorted_vals, 99),
    }


def suggest_threshold(stats, metric_name):
    """Suggest threshold based on observed statistics.

    策略：
    - warning: p95 × 1.2 (正常運行時 95% 的值再加 20% 緩衝)
    - critical: p99 × 1.5 (接近極限值再加 50% 緩衝)
    - 若觀測樣本不足 (<10)，不給建議
    - 四捨五入到兩位小數，但不低於 0.01：建議 0 等於「有任何一次就響」
    """
    warning_only = DEFAULT_METRICS.get(metric_name, {}).get("warning_only", False)
    if stats["count"] < 10:
        return {"warning": None, "critical": None, "note": "樣本不足，建議延長觀測時間"}

    warning = None
    critical = None

    if stats["p95"] is not None and stats["p95"] > 0:
        warning = max(round(stats["p95"] * 1.2, 2), 0.01)
    if warning_only:
        return {"warning": warning, "critical": None, "note": "基於 p95×1.2；沒有 critical 這一級"}
    if stats["p99"] is not None and stats["p99"] > 0:
        critical = max(round(stats["p99"] * 1.5, 2), 0.01)

    return {"warning": warning, "critical": critical, "note": "基於 p95×1.2 / p99×1.5"}


@exit_on_output_write_error
def main():
    """CLI entry point: Baseline Discovery 工具。."""
    try_utf8_stdout()
    parser = ToolArgumentParser(
        description=i18n_text("觀測一個租戶的 MariaDB 與容器負載，印出統計摘要與閾值建議",
                              "Watch one tenant's MariaDB and container load, then print a "
                              "statistics summary and threshold suggestions"),
    )
    parser.add_argument("--tenant", required=True, metavar="NAME",
                        help=i18n_text("租戶 ID", "Tenant ID"))
    add_prometheus_arg(parser)
    parser.add_argument("--duration", type=positive_int_seconds, default=600, metavar="SECONDS",
                        help=i18n_text("觀測多久，正整數秒；不得小於 --interval（預設：600）",
                                       "How long to watch, in whole seconds; not below --interval (default: 600)"))
    parser.add_argument("--interval", type=positive_int_seconds, default=15, metavar="SECONDS",
                        help=i18n_text("每隔幾秒採樣一次，正整數（預設：15）", "Seconds between samples, a whole number (default: 15)"))
    parser.add_argument("--metrics", default=None, metavar="LIST",
                        help=i18n_text("只觀測這些指標，逗號分隔（預設：全部）",
                                       "Watch only these metrics, comma-separated (default: all)"))
    parser.add_argument("-o", "--output-dir", default="baseline_output",
                        type=output_dir_type(),  # #3982: `-` names no directory
                        metavar="DIR",
                        help=i18n_text("CSV 寫到哪個目錄，不存在會建立（預設：baseline_output）",
                                       "Directory the CSV files go to, created if missing (default: baseline_output)"))
    parser.add_argument("--dry-run", action="store_true",
                        help=i18n_text("只列出要觀測的指標與查詢，不採樣",
                                       "Only list the metrics and their queries, without sampling"))

    args = parser.parse_args()
    # 各自合法、組合起來卻一次都採不到：0 次採樣仍產出空 CSV 與 rc 0（#3001）。
    if args.duration < args.interval:
        parser.error(f"--duration ({args.duration}s) 小於 --interval ({args.interval}s)，"
                     "一次都採樣不到；--duration 至少要等於 --interval")

    # 選擇指標
    if args.metrics:
        metric_keys = [m.strip() for m in args.metrics.split(",")]
    else:
        metric_keys = list(DEFAULT_METRICS.keys())

    metrics = {}
    for key in metric_keys:
        if key not in DEFAULT_METRICS:
            print(f"⚠️  未知指標: {key}（可用: {', '.join(DEFAULT_METRICS.keys())}）",
                  file=sys.stderr)
            continue
        metrics[key] = DEFAULT_METRICS[key].copy()
        metrics[key]["query"] = metrics[key]["query"].format(tenant=args.tenant)

    if not metrics:
        print("錯誤: 無有效指標可觀測", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # Dry-run
    if args.dry_run:
        print(f"\n📋 Baseline Discovery — Dry Run")
        print(f"   Tenant: {args.tenant}")
        print(f"   Duration: {args.duration}s, Interval: {args.interval}s")
        print(f"   Samples: ~{args.duration // args.interval}")
        print("   Namespace: 假設與租戶 ID 同名；實際執行時會先向 Prometheus 查")
        print(f"\n觀測指標:")
        for key, info in metrics.items():
            print(f"  • {key}: {info['description']}")
            print(f"    Query: {info['query']}")
        return

    # 開始觀測
    prom = prometheus_url(args.prometheus)  # #3528: env judged here
    total_samples = args.duration // args.interval
    failed_queries: list[str] = []
    by_namespace = [k for k, m in metrics.items() if f'namespace="{args.tenant}"' in m["query"]]
    if by_namespace:
        try:
            namespaces, note = tenant_namespaces(prom, args.tenant)
        except QueryError as exc:
            failed_queries.append(f"namespace: {exc}")
            namespaces, note = [args.tenant], "查詢租戶的 namespace 失敗，假設與租戶 ID 同名"
        if note:
            print(f"⚠️  {note}", file=sys.stderr)
        for key in by_namespace:
            if namespaces or _lib_tenant_read.JOB_MATCHER in metrics[key]["query"]:
                metrics[key]["query"] = in_namespaces(metrics[key]["query"], args.tenant, namespaces)
            else:
                del metrics[key]
        if not metrics:
            print("錯誤: 無有效指標可觀測", file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)
    print(f"\n🔍 Baseline Discovery — 開始觀測")
    print(f"   Tenant: {args.tenant}")
    print(f"   Prometheus: {prom}")
    print(f"   Duration: {args.duration}s, Interval: {args.interval}s")
    print(f"   Expected samples: {total_samples}")
    print(f"   Metrics: {', '.join(metrics.keys())}")
    print()

    # 收集數據
    samples = {key: [] for key in metrics}
    timestamps = []
    failed_per_key = {key: 0 for key in metrics}
    non_finite_per_key = {key: 0 for key in metrics}

    for i in range(total_samples):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        timestamps.append(ts)
        # One line a sample: the output filter prints a CR as `?` (#4626).
        print(f"  採樣 {i+1}/{total_samples} ({ts})", flush=True)

        for key, info in metrics.items():
            try:
                results = query_prometheus(prom, info["query"])
            except QueryError as exc:
                # #3133: not measured — the point stays empty in the CSV, is
                # counted, and the run ends partial (rc 2), never "樣本不足".
                failed_queries.append(f"{key}: {exc}")
                failed_per_key[key] += 1
                samples[key].append(None)
            else:
                value = extract_scalar(results)
                if value is None and non_finite_answer(results):
                    non_finite_per_key[key] += 1
                samples[key].append(value)

        if i < total_samples - 1:
            time.sleep(args.interval)

    print(f"\n✅ 觀測完成：共 {total_samples} 個採樣點\n")

    def failed_note(key):
        """#3133: a point not measured is named as such — never as too few samples."""
        n = failed_per_key[key]
        return f"查詢失敗 {n}/{total_samples} 次，本列不完整" if n else None

    def non_finite_note(key):
        """#4618: a point whose value is NaN / ±Inf is named as such — never
        as no data, nor as the note for a missing series (no limit set...)."""
        n = non_finite_per_key[key]
        return (f"{n}/{total_samples} 個採樣點的值是 NaN／±Inf（序列有回應、但值不是數字），"
                "未計入統計" if n else None)

    def caveats(key):
        """The notes above that apply to *key*, in that order."""
        return [n for n in (failed_note(key), non_finite_note(key)) if n]

    def no_row_points(key):
        """Points answered with no row at all — neither failed nor a value
        that is not a number: the ones the no-data note is about. With
        `caveats` they are still named (review of #4618)."""
        return (total_samples - failed_per_key[key] - non_finite_per_key[key]
                - all_stats[key]["count"])

    # 計算統計
    all_stats = {}
    for key in metrics:
        all_stats[key] = compute_stats(samples[key])

    # 輸出報告
    print(f"{'='*70}")
    print(f"📊 Baseline Discovery Report — {args.tenant}")
    print(f"{'='*70}\n")

    for key, info in metrics.items():
        stats = all_stats[key]
        suggestion = suggest_threshold(stats, key)

        print(f"■ {key} ({info['description']})")
        print(f"  Unit: {info['unit']}")

        for caveat in caveats(key):
            print(f"  ⚠️  {caveat}")
        if stats["count"] == 0:
            if not no_row_points(key):
                print()
                continue
            print(f"  ⚠️  無有效資料")
            if info.get("bounded"):
                print(f"  {info['no_data_note']}")
            print()
            continue

        print(f"  Samples: {stats['count']}")
        print(f"  Range: {stats['min']:.2f} ~ {stats['max']:.2f}")
        print(f"  Average: {stats['avg']:.2f}")
        print(f"  Percentiles: p50={stats['p50']:.2f}  p90={stats['p90']:.2f}  "
              f"p95={stats['p95']:.2f}  p99={stats['p99']:.2f}")

        if info.get("bounded") and stats["count"] >= 10:
            print(f"  💡 {percent_verdict(stats, info['config_key'], info['remedy'])[0]}")
        elif suggestion["warning"] is not None:
            no_key = "" if info.get("config_key") else "；沒有租戶閾值 key，僅供參考"
            critical = "" if suggestion["critical"] is None else f"critical: {suggestion['critical']}  "
            print(f"  💡 建議 warning: {suggestion['warning']}  "
                  f"{critical}({suggestion['note']}{no_key})")
        else:
            print(f"  💡 {suggestion['note']}")
        print()

    # 寫入 CSV
    #
    # CRLF note: csv.writer emits "\r\n" line terminators per RFC 4180; a
    # text-mode open that translates "\n" (Windows) would put "\r\r\n" on
    # disk. write_operator_output opens with newline="\n", so the writer's
    # terminators reach disk verbatim.
    ensure_dir(args.output_dir, flag="-o/--output-dir")  # #3982: the directory entry

    def _write_csv_secure(path: str, body_with_bom: str) -> None:
        # #1789: the `with` lives INSIDE this helper, not around its two call
        # sites: the static pin walks up from a sink and stops at the
        # enclosing `def`, so a wrapper around the CALL would leave these two
        # sinks reading as bare.
        with output_write(path, flag="-o/--output-dir"):
            # #3107: the one writer of operator-named output — 0o600 on a
            # regular file this euid owns; the bytes as before (no newline
            # translation of the CSV's \r\n, the BOM as EF BB BF).
            write_operator_output(path, body_with_bom, flag="-o/--output-dir")

    # 原始時間序列
    ts_path = str(Path(args.output_dir) / f"baseline-{args.tenant}-timeseries.csv")
    buf = io.StringIO()
    writer = csv.writer(buf)
    header = ["timestamp"] + list(metrics.keys())
    writer.writerow(header)
    for i, ts in enumerate(timestamps):
        row = [ts] + [samples[key][i] for key in metrics]
        writer.writerow(row)
    _write_csv_secure(ts_path, "\ufeff" + buf.getvalue())

    # 統計摘要 + 建議
    summary_path = str(Path(args.output_dir) / f"baseline-{args.tenant}-summary.csv")
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "metric", "unit", "samples", "min", "max", "avg",
        "p50", "p90", "p95", "p99",
        "suggested_warning", "suggested_critical", "note",
    ])
    for key, info in metrics.items():
        stats = all_stats[key]
        suggestion = suggest_threshold(stats, key)
        if info.get("bounded"):
            verdict = (percent_verdict(stats, info["config_key"], info["remedy"])[0]
                       if stats["count"] >= 10 else
                       (info["no_data_note"] if stats["count"] == 0 else suggestion["note"]))
            suggestion = {"warning": None, "critical": None, "note": verdict}
        note = suggestion["note"]
        if caveats(key):
            note = "；".join(caveats(key) + (
                [] if stats["count"] == 0 and not no_row_points(key) else [note]))
        writer.writerow([
            key, info["unit"], stats["count"],
            stats["min"], stats["max"], stats["avg"],
            stats["p50"], stats["p90"], stats["p95"], stats["p99"],
            suggestion["warning"], suggestion["critical"], note,
        ])
    _write_csv_secure(summary_path, "\ufeff" + buf.getvalue())

    print(f"📁 輸出:")
    print(f"  時間序列: {ts_path}")
    print(f"  統計摘要: {summary_path}")

    # 建議 patch 指令
    print(f"\n{'='*70}")
    print("💡 建議的閾值（下面用 patch-config 的寫法表示，先決條件見下方 ⛔）:")
    print(f"{'='*70}")
    # #1447: these lines used to name `scripts/tools/patch_config.py`, a path
    # that exists in neither the customer's repository nor (since the tools
    # moved under `ops/`) this one. The subcommand form is what the reader
    # actually has — but "可直接執行" was still not true of it, so the
    # prerequisite is stated rather than implied.
    print(f"（`da-tools` 的取得方式見 {DOCS_INSTALL_URL}）")
    print("⛔ patch-config 改的是你本機的 conf.d（--config-dir 指向你 repo 的 conf.d/），"
          "不連叢集。")
    print("   寫完用 git diff 檢查、commit，再照你的部署流程把 conf.d 送上叢集。\n")

    for key, info in metrics.items():
        suggestion = suggest_threshold(all_stats[key], key)
        if info.get("bounded"):
            if all_stats[key]["count"] >= 10:
                print(f"  # {key}: {percent_verdict(all_stats[key], info['config_key'], info['remedy'])[0]}")
                print()
            continue
        if suggestion["warning"] is not None:
            config_key = info["config_key"]
            print(f"  # {key}: warning={suggestion['warning']}")
            if config_key is None:
                # issue 1196: no tenant key reads this measurement, so a
                # patch-config line would set a key that changes nothing.
                print(f"  #   no tenant threshold key for this one: {info['no_key_reason']}")
                print()
                continue
            print(f"  da-tools patch-config {args.tenant} {config_key} {suggestion['warning']} --config-dir conf.d/")
            if suggestion["critical"] is not None:
                print(f"  da-tools patch-config {args.tenant} {config_key}_critical {suggestion['critical']} --config-dir conf.d/")
            print()

    if failed_queries:
        # #3133: what was measured is reported above; the run is partial.
        print(f"ERROR: Prometheus query failed for {len(failed_queries)} sample(s); "
              f"the report is partial (first: {failed_queries[0]})", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
