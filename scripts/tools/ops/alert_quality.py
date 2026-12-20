#!/usr/bin/env python3
"""alert_quality.py — 警報品質評估工具。

分析 Prometheus 的 ``ALERTS`` 歷史，對每個 alertname × tenant 組合計算品質指標：

1. **Noise Score** — 單位時間內 firing 次數（反覆震盪偵測）
2. **Stale Score** — 長期未 fire 的警報（閾值可能已失去意義）
3. **Resolution Latency** — firing → resolved 平均時間

#3212：先前的第 4 項 Suppression Ratio（與 ``--alertmanager``）已移除——它從來
沒量對過：Alertmanager v2 的 ``filter`` 比對 label，``alertstate=suppressed``
永遠回空，分子恆 0；而分子是當下告警筆數、分母是 ``--period`` 的樣本點數，
兩者不是同一個單位，也不是同一段時間。沒有任何來源能回答「期間內、分租戶的
抑制比例」，所以不報這個數。

產出 per-tenant JSON 報告，可嵌入 Grafana dashboard 或作為 CI gate。

用法:
    da-tools alert-quality --prometheus http://localhost:9090 --period 30d
    da-tools alert-quality --prometheus http://localhost:9090 --period 7d --json
    da-tools alert-quality --prometheus http://localhost:9090 --period 30d --tenant <tenant>
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Imports from shared library
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from _lib_io import safe_label  # noqa: E402
from _lib_i18n import detect_cli_lang  # noqa: E402
from _lib_validation import parse_duration_seconds  # noqa: E402
from _lib_prometheus import QueryError, prometheus_range  # noqa: E402
# #3213: a sample is read once, by the lib (+Inf / -Inf / NaN included).
from _lib_prometheus import finite_row_samples  # noqa: E402
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)

# `try_utf8_stdout`: on a legacy Windows cp950/cp936 console, emoji print as
# themselves; without it they degrade to backslash escapes (importing
# _lib_compat already sets errors="backslashreplace", so not a crash) (#489).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, os.path.join(str(_THIS_DIR), ".."))
from _lib_compat import try_utf8_stdout  # noqa: E402
from _lib_exitcodes import (  # noqa: E402
    EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, CallerError, Report)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
from _lib_validation import is_valid_tenant_id, tenant_id_rule  # noqa: E402  (ADR-035)
from _lib_io import add_prometheus_arg, prometheus_url  # noqa: E402  (#3528)

#: #3528: optional since the dispatcher stopped appending it.
HELP_PROMETHEUS = "Prometheus URL (default: $PROMETHEUS_URL, else http://localhost:9090)"

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
# 品質等級閾值
NOISE_THRESHOLDS = {"HIGH": 20, "MEDIUM": 10}  # firings / period
STALE_DAYS = 14  # 超過此天數未 fire 視為 stale
FLAPPING_RESOLUTION_SECS = 300  # <5min = flapping

# 品質評級
GRADE_GOOD = "GOOD"
GRADE_WARN = "WARN"
GRADE_BAD = "BAD"



# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------
@dataclass
class AlertQualityMetrics:
    """單一 alertname × tenant 的品質指標。"""

    alertname: str
    tenant: str
    # Noise: 震盪偵測
    fire_count: int = 0
    noise_grade: str = GRADE_GOOD
    # Stale: 閾值失效偵測
    last_fired_ts: float = 0.0
    days_since_last_fire: float = 0.0
    stale_grade: str = GRADE_GOOD
    # Resolution latency
    avg_resolution_secs: float = 0.0
    resolution_grade: str = GRADE_GOOD
    # Samples of ALERTS read for this alertname × tenant
    total_alerts: int = 0
    # Overall
    overall_grade: str = GRADE_GOOD
    # #3213: ALERTS samples that were +Inf / -Inf / NaN, left out of every
    # count above (ALERTS is 0 / 1; a non-finite value is no state).
    non_finite_samples_dropped: int = 0


@dataclass
class TenantQualityReport:
    """單一 tenant 的品質報告。"""

    tenant: str
    period_days: float = 0
    total_alertnames: int = 0
    good_count: int = 0
    warn_count: int = 0
    bad_count: int = 0
    score: float = 100.0  # 0-100 綜合分數
    alerts: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class QualityReport:
    """完整品質評估報告。"""

    timestamp: str = ""
    period: str = ""
    tenants: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Core computation engine
# ---------------------------------------------------------------------------
def query_prometheus_alerts(
    prom_url: str,
    metric: str,
    period_seconds: int,
    *,
    tenant: Optional[str] = None,
    timeout: int = 30,
) -> list[dict[str, Any]]:
    """查詢 Prometheus ALERTS metric 歷史資料。

    Args:
        prom_url: Prometheus base URL。
        metric: Metric 名稱（ALERTS 或 ALERTS_FOR_STATE）。
        period_seconds: 回溯秒數。
        tenant: 可選，篩選特定 tenant。
        timeout: HTTP timeout。

    Returns:
        Prometheus range query 結果清單。

    Raises:
        QueryError: 查詢沒量成（連線、HTTP 非 2xx、``status`` 非 success、
            成功回應但形狀不對）。訊息是錯誤原文（#3065、#3133）。
        CallerError: ``tenant`` 不合法（#3073：以前回 ``[]``，讀起來像
            「沒有 firing」）。
    """
    end_ts = time.time()
    start_ts = end_ts - period_seconds
    step = range_step(period_seconds)

    label_filter = '{alertstate="firing"}'
    if tenant:
        _require_valid_tenant(tenant)
        label_filter = f'{{alertstate="firing",tenant="{tenant}"}}'

    query = f"{metric}{label_filter}"
    # Fetch core and response-shape check live in _lib_prometheus
    # (#3133): the lib percent-encodes the whole param set — the raw
    # PromQL carries `{`, `}` and `"` (#1112 InvalidURL bug-class) — and
    # raises QueryError for a query it did not get an answer to, so it is
    # never collapsed into [] (#3065) — an empty result reads as "nothing fired".
    return prometheus_range(prom_url, query, start_ts, end_ts, step, timeout=timeout)


def range_step(period_seconds: int) -> int:
    """range 查詢的 step：自適應、最小 60s。`analyze_from_prometheus` 用同一個
    值判斷兩個樣本之間有沒有缺點（缺點＝那段時間沒在 firing）。"""
    return max(60, period_seconds // 1000)


def period_in_days(period_seconds: int) -> float:
    """``--period`` 的天數，不截成整天（以前 ``// 86400``：36h 當 1 天、
    12h 被 ``or 1`` 當 1 天）。整數天回 int，JSON 照舊是 ``30``。"""
    days = round(period_seconds / 86400, 3)
    return int(days) if days == int(days) else days


def _require_valid_tenant(tenant: str) -> None:
    """``tenant`` goes into a PromQL / Alertmanager matcher: an invalid one
    is a caller error, not an empty result (#3073)."""
    if not is_valid_tenant_id(tenant):
        raise CallerError(f"invalid tenant name '{tenant}' ({tenant_id_rule()[1]})")


def compute_noise_score(fire_count: int, period_days: float) -> tuple[int, str]:
    """計算 Noise Score（震盪分數）。

    Args:
        fire_count: 期間內 firing 次數。
        period_days: 觀察天數（可為小數，例如 36h = 1.5）。

    Returns:
        (normalized_fire_count, grade) — 標準化到 30 天的 fire 次數 + 評級。
    """
    if period_days <= 0:
        return fire_count, GRADE_GOOD

    # 標準化到 30 天
    normalized = int(fire_count * 30 / period_days)

    if normalized >= NOISE_THRESHOLDS["HIGH"]:
        return normalized, GRADE_BAD
    if normalized >= NOISE_THRESHOLDS["MEDIUM"]:
        return normalized, GRADE_WARN
    return normalized, GRADE_GOOD


def compute_stale_score(
    last_fired_ts: float,
    now: float,
    period_days: int,
) -> tuple[float, str]:
    """計算 Stale Score（閾值失效分數）。

    Args:
        last_fired_ts: 最後一次 firing 的 UNIX timestamp。
        now: 當前 UNIX timestamp。
        period_days: 觀察期間天數。

    Returns:
        (days_since_last_fire, grade)。
    """
    if last_fired_ts <= 0:
        # 從未 fire 過（在觀察期間內）
        return float(period_days), GRADE_WARN

    days_since = (now - last_fired_ts) / 86400
    if days_since >= STALE_DAYS:
        return days_since, GRADE_WARN
    return days_since, GRADE_GOOD


def compute_resolution_latency(
    durations: list[float],
) -> tuple[float, str]:
    """計算 Resolution Latency（解決延遲）。

    Args:
        durations: firing → resolved 的秒數清單。

    Returns:
        (avg_seconds, grade) — 平均秒數 + 評級。
    """
    if not durations:
        return 0.0, GRADE_GOOD

    avg = sum(durations) / len(durations)

    # 太短 = flapping（<5min），太長 = 無人處理（>24h）
    if avg < FLAPPING_RESOLUTION_SECS:
        return avg, GRADE_BAD  # flapping
    if avg > 86400:
        return avg, GRADE_WARN  # 超過 24h 無人處理
    return avg, GRADE_GOOD


def compute_overall_grade(metrics: AlertQualityMetrics) -> str:
    """綜合三項指標決定 overall grade。

    任一項 BAD → overall BAD。
    兩項以上 WARN → overall BAD。
    一項 WARN → overall WARN。
    全 GOOD → overall GOOD。
    """
    grades = [
        metrics.noise_grade,
        metrics.stale_grade,
        metrics.resolution_grade,
    ]

    bad_count = grades.count(GRADE_BAD)
    warn_count = grades.count(GRADE_WARN)

    if bad_count > 0:
        return GRADE_BAD
    if warn_count >= 2:
        return GRADE_BAD
    if warn_count == 1:
        return GRADE_WARN
    return GRADE_GOOD


def compute_tenant_score(alerts: list[AlertQualityMetrics]) -> float:
    """計算 tenant 綜合分數（0-100）。

    GOOD=100, WARN=50, BAD=0，取所有 alertname 的平均。
    """
    if not alerts:
        return 100.0

    score_map = {GRADE_GOOD: 100, GRADE_WARN: 50, GRADE_BAD: 0}
    total = sum(score_map.get(a.overall_grade, 50) for a in alerts)
    return round(total / len(alerts), 1)


# ---------------------------------------------------------------------------
# Prometheus-based analysis (main path)
# ---------------------------------------------------------------------------
def analyze_from_prometheus(
    prom_url: str,
    period_seconds: int,
    *,
    tenant: Optional[str] = None,
) -> list[AlertQualityMetrics]:
    """從 Prometheus ALERTS metric 分析品質。

    Args:
        prom_url: Prometheus URL。
        period_seconds: 回溯秒數。
        tenant: 可選，篩選特定 tenant。

    Returns:
        每個 alertname × tenant 的品質指標清單。
    """
    now = time.time()
    period_days = period_in_days(period_seconds)
    step = range_step(period_seconds)
    # 兩個樣本相隔超過這個值＝中間至少缺一個點＝那段時間沒在 firing。
    gap = step * 1.5

    # 查詢 ALERTS metric
    results = query_prometheus_alerts(
        prom_url, "ALERTS", period_seconds, tenant=tenant,
    )

    # 按 alertname × tenant 聚合
    alert_data: dict[tuple[str, str], dict[str, Any]] = {}
    for series in results:
        labels = series.get("metric", {})
        aname = labels.get("alertname", "unknown")
        tname = labels.get("tenant", "unknown")
        key = (aname, tname)

        if key not in alert_data:
            alert_data[key] = {
                "fire_transitions": 0,
                "last_fired_ts": 0.0,
                "durations": [],
                "total": 0,
                "dropped": 0,
            }

        values, dropped = finite_row_samples(series)
        alert_data[key]["dropped"] += dropped
        if not values:
            continue

        # 計算 fire transitions（0→1 轉換次數）。查的是
        # alertstate="firing"：沒在 firing 時 Prometheus 不回樣本、不會有 0，
        # 所以兩個樣本之間的缺點也是「解除」——以前只認 0，一支震盪的
        # 告警整段只算 1 次 firing。解除時點取最後一個 firing 樣本的下一個
        # step（缺的第一個點），與看到 0 樣本時取 0 樣本的時點同義。
        prev_val = 0
        prev_ts = 0.0
        fire_start = 0.0
        for ts_f, sample in values:
            val = int(sample)
            alert_data[key]["total"] += 1

            # Only a gap that ends in another firing sample: an explicit 0
            # after it already says when the alert resolved (below).
            if val == 1 and prev_val == 1 and ts_f - prev_ts > gap:
                if fire_start > 0:
                    duration = prev_ts + step - fire_start
                    if duration > 0:
                        alert_data[key]["durations"].append(duration)
                fire_start = 0.0
                prev_val = 0

            if val == 1 and prev_val == 0:
                # 新的 firing 事件
                alert_data[key]["fire_transitions"] += 1
                fire_start = ts_f
            elif val == 0 and prev_val == 1 and fire_start > 0:
                # Resolved
                duration = ts_f - fire_start
                if duration > 0:
                    alert_data[key]["durations"].append(duration)
                fire_start = 0.0

            if val == 1 and ts_f > alert_data[key]["last_fired_ts"]:
                alert_data[key]["last_fired_ts"] = ts_f

            prev_val = val
            prev_ts = ts_f

    # 組裝指標
    metrics_list: list[AlertQualityMetrics] = []
    for (aname, tname), data in sorted(alert_data.items()):
        m = AlertQualityMetrics(alertname=aname, tenant=tname)

        # Noise
        m.fire_count, m.noise_grade = compute_noise_score(
            data["fire_transitions"], period_days,
        )

        # Stale
        m.last_fired_ts = data["last_fired_ts"]
        m.days_since_last_fire, m.stale_grade = compute_stale_score(
            data["last_fired_ts"], now, period_days,
        )

        # Resolution latency
        m.avg_resolution_secs, m.resolution_grade = compute_resolution_latency(
            data["durations"],
        )

        m.total_alerts = data["total"]

        # Overall
        m.overall_grade = compute_overall_grade(m)
        m.non_finite_samples_dropped = data["dropped"]
        metrics_list.append(m)

    return metrics_list


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------
def generate_report(
    metrics: list[AlertQualityMetrics],
    period: str,
) -> QualityReport:
    """從指標清單生成完整報告。

    Args:
        metrics: AlertQualityMetrics 清單。
        period: 期間字串（如 "30d"）。

    Returns:
        QualityReport 物件。
    """
    report = QualityReport(
        timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        period=period,
    )

    # 按 tenant 分組
    tenant_map: dict[str, list[AlertQualityMetrics]] = {}
    for m in metrics:
        tenant_map.setdefault(m.tenant, []).append(m)

    total_good = 0
    total_warn = 0
    total_bad = 0

    for tname in sorted(tenant_map):
        alerts = tenant_map[tname]
        t_report = TenantQualityReport(tenant=tname)
        period_secs = parse_duration_seconds(period)
        t_report.period_days = period_in_days(period_secs) if period_secs else 0
        t_report.total_alertnames = len(alerts)
        t_report.good_count = sum(1 for a in alerts if a.overall_grade == GRADE_GOOD)
        t_report.warn_count = sum(1 for a in alerts if a.overall_grade == GRADE_WARN)
        t_report.bad_count = sum(1 for a in alerts if a.overall_grade == GRADE_BAD)
        t_report.score = compute_tenant_score(alerts)
        t_report.alerts = [asdict(a) for a in alerts]

        total_good += t_report.good_count
        total_warn += t_report.warn_count
        total_bad += t_report.bad_count

        report.tenants.append(asdict(t_report))

    report.summary = {
        "total_tenants": len(tenant_map),
        "total_alertnames": len(metrics),
        "good": total_good,
        "warn": total_warn,
        "bad": total_bad,
        "overall_score": round(
            sum(t["score"] for t in report.tenants) / max(len(report.tenants), 1), 1,
        ),
        # #3213: disclosed, not hidden: samples no count above includes.
        "non_finite_samples_dropped": sum(m.non_finite_samples_dropped for m in metrics),
    }

    return report


def print_text_report(report: QualityReport) -> None:
    """印出人類可讀的文字報告。"""
    lang = detect_cli_lang()

    if lang == "zh":
        print("=" * 60)
        print(f"  警報品質評估報告")
        print(f"  期間: {report.period}  |  時間: {report.timestamp}")
        print("=" * 60)
    else:
        print("=" * 60)
        print(f"  Alert Quality Report")
        print(f"  Period: {report.period}  |  Generated: {report.timestamp}")
        print("=" * 60)

    summary = report.summary
    print()
    grade_label = "評級" if lang == "zh" else "Grade"
    print(f"  {grade_label}: {summary.get('good', 0)} GOOD / "
          f"{summary.get('warn', 0)} WARN / "
          f"{summary.get('bad', 0)} BAD")
    score_label = "綜合分數" if lang == "zh" else "Overall Score"
    print(f"  {score_label}: {summary.get('overall_score', 0)}/100")
    dropped = summary.get("non_finite_samples_dropped", 0)
    if dropped:
        print(f"  略過 {dropped} 個非有限樣本值（+Inf／-Inf／NaN），未計入上列評估"
              if lang == "zh" else
              f"  {dropped} non-finite sample value(s) (+Inf / -Inf / NaN) left out of the grades above")
    print()

    for t in report.tenants:
        print("-" * 60)
        tenant_label = "租戶" if lang == "zh" else "Tenant"
        print(f"  {tenant_label}: {t['tenant']}  "
              f"(Score: {t['score']}/100, "
              f"{t['good_count']}G/{t['warn_count']}W/{t['bad_count']}B)")
        print()

        # 只顯示 WARN/BAD 的詳細資訊（GOOD 的省略）
        problem_alerts = [
            a for a in t["alerts"]
            if a["overall_grade"] != GRADE_GOOD
        ]
        if not problem_alerts:
            ok_label = "所有警報品質良好" if lang == "zh" else "All alerts in good standing"
            print(f"    ✓ {ok_label}")
            continue

        for a in problem_alerts:
            print(f"    [{a['overall_grade']}] {a['alertname']}")
            issues: list[str] = []
            if a["noise_grade"] != GRADE_GOOD:
                noise_label = "震盪" if lang == "zh" else "Noise"
                issues.append(f"{noise_label}: {a['fire_count']} fires/30d")
            if a["stale_grade"] != GRADE_GOOD:
                stale_label = "閒置" if lang == "zh" else "Stale"
                issues.append(f"{stale_label}: {a['days_since_last_fire']:.0f}d")
            if a["resolution_grade"] != GRADE_GOOD:
                if a["avg_resolution_secs"] < FLAPPING_RESOLUTION_SECS:
                    res_label = "抖動" if lang == "zh" else "Flapping"
                else:
                    res_label = "解決延遲" if lang == "zh" else "Slow resolution"
                issues.append(f"{res_label}: {a['avg_resolution_secs']:.0f}s")
            if issues:
                print(f"           {' | '.join(issues)}")
        print()

    print("=" * 60)


def generate_markdown(report: QualityReport) -> str:
    """生成 Markdown 格式報告。"""
    lines: list[str] = []
    lines.append(f"## Alert Quality Report — {report.period}")
    lines.append("")
    lines.append(f"Generated: {report.timestamp}")
    lines.append("")

    s = report.summary
    lines.append(f"**Overall Score: {s.get('overall_score', 0)}/100** "
                 f"({s.get('good', 0)} GOOD / {s.get('warn', 0)} WARN / {s.get('bad', 0)} BAD)")
    lines.append("")
    if s.get("non_finite_samples_dropped"):
        # #3213: disclosed in every format, not only --json / text
        lines.append(f"> {s['non_finite_samples_dropped']} non-finite sample value(s) "
                     "(+Inf / -Inf / NaN) left out of the grades")
        lines.append("")

    lines.append("| Tenant | Score | GOOD | WARN | BAD |")
    lines.append("|--------|-------|------|------|-----|")
    for t in report.tenants:
        lines.append(
            f"| {t['tenant']} | {t['score']} | "
            f"{t['good_count']} | {t['warn_count']} | {t['bad_count']} |"
        )
    lines.append("")

    # 詳細問題清單
    for t in report.tenants:
        problems = [a for a in t["alerts"] if a["overall_grade"] != GRADE_GOOD]
        if not problems:
            continue
        lines.append(f"### {t['tenant']}")
        lines.append("")
        lines.append("| Alert | Grade | Noise | Stale | Resolution |")
        lines.append("|-------|-------|-------|-------|------------|")
        for a in problems:
            lines.append(
                f"| `{a['alertname']}` | {a['overall_grade']} | "
                f"{a['fire_count']}/30d | {a['days_since_last_fire']:.0f}d | "
                f"{a['avg_resolution_secs']:.0f}s |"
            )
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    """建立 CLI 參數解析器。"""
    lang = detect_cli_lang()

    if lang == "zh":
        parser = ToolArgumentParser(
            description="警報品質評估 — 分析 Prometheus ALERTS 歷史以識別問題警報",
        )
        add_prometheus_arg(parser, help_text=HELP_PROMETHEUS)
        parser.add_argument("--period", default="30d", help="分析期間（預設: 30d）")
        parser.add_argument("--tenant", help="篩選特定租戶")
        add_json_arg(parser, "JSON 格式輸出", dest="json_output")
        parser.add_argument("--markdown", action="store_true", help="Markdown 格式輸出")
        parser.add_argument("--ci", action="store_true", help="CI 模式: BAD 時 exit code 1")
        parser.add_argument("--min-score", type=float, default=0, help="CI 最低分數門檻（預設: 0）")
    else:
        parser = ToolArgumentParser(
            description="Alert Quality Scoring — analyze the Prometheus ALERTS history to identify problem alerts",
        )
        add_prometheus_arg(parser, help_text=HELP_PROMETHEUS)
        parser.add_argument("--period", default="30d", help="Analysis period (default: 30d)")
        parser.add_argument("--tenant", help="Filter to specific tenant")
        add_json_arg(parser, "JSON output", dest="json_output")
        parser.add_argument("--markdown", action="store_true", help="Markdown output")
        parser.add_argument("--ci", action="store_true", help="CI mode: exit 1 if any BAD alert")
        parser.add_argument("--min-score", type=float, default=0, help="CI minimum score threshold (default: 0)")

    return parser


def main() -> "int | Report":
    """CLI 進入點。"""
    try_utf8_stdout()
    parser = build_parser()
    args = parser.parse_args()

    period_secs = parse_duration_seconds(args.period)
    if not period_secs:
        print(f"Error: invalid period '{args.period}'", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    if args.tenant and not is_valid_tenant_id(args.tenant):
        print(f"Error: invalid tenant name '{args.tenant}' "
              f"({tenant_id_rule()[1]})",
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # 分析
    try:
        metrics = analyze_from_prometheus(
            prometheus_url(args.prometheus),  # #3528: env judged here
            period_secs,
            tenant=args.tenant,
        )
    except QueryError as exc:
        # #3065: Prometheus 沒量成，不是「沒有警報」— 不出報告、不走 CI gate。
        print(f"Error: {exc.source} query failed: {safe_label(str(exc))}",
              file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # 產生報告
    report = generate_report(metrics, args.period)

    # CI gate
    failed = False
    if args.ci:
        score = report.summary.get("overall_score", 100)
        bad_count = report.summary.get("bad", 0)
        failed = bad_count > 0 or score < args.min_score

    # 輸出。結束碼在每個 return 寫明：CLI-contract lint 從這裡讀出可能的結束碼。
    if args.json_output:
        # #3216: run() encodes it
        return Report(asdict(report), EXIT_VIOLATION if failed else EXIT_OK)
    if args.markdown:
        print(generate_markdown(report))
    else:
        print_text_report(report)
    return EXIT_VIOLATION if failed else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
