#!/usr/bin/env python3
"""alert_correlate.py — 告警關聯分析引擎（離線 CLI 模式）。

分析 Alertmanager 歷史告警，以時間窗口聚合跨 tenant 事件，計算關聯分數，
推斷 root cause 候選。

用法:
    da-tools alert-correlate --prometheus http://localhost:9090 --window 5m
    da-tools alert-correlate --input alerts.json --window 5m --json
    da-tools alert-correlate --prometheus http://localhost:9090 --min-score 0.5 --ci
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import textwrap
import urllib.parse
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import List, Optional

# ---------------------------------------------------------------------------
# Imports from shared library
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from _lib_io import add_prometheus_arg, prometheus_url  # noqa: E402
from _lib_i18n import detect_cli_lang  # noqa: E402
from _lib_validation import parse_duration_seconds  # noqa: E402
# #3133: alerts are read by the lib; a Prometheus that does not answer raises
# QueryError (rc 2) — never "no alerts".
from _lib_prometheus import QueryError, alertmanager_alerts, prometheus_alerts  # noqa: E402
from _lib_i18n import in_lang  # noqa: E402  (the one text-table lookup)
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
from _lib_exitcodes import EXIT_OK, EXIT_VIOLATION, EXIT_CALLER_ERROR, Report  # noqa: E402
from _lib_exitcodes import CallerError  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
import _lib_input  # noqa: E402  (#3445: --input is read by the lib)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
DEFAULT_WINDOW_SECS = 300  # 5 minutes
MIN_CORRELATION_SCORE = 0.3

_HELP = {
    "desc": {
        "zh": "告警關聯分析：時間窗口聚合 + 跨 tenant 關聯評分 + root cause 推斷",
        "en": "Alert correlation analysis: time-window clustering + cross-tenant scoring + root cause inference",
    },
    "window": {
        "zh": "多近的告警算同一群，例如 5m；要帶單位（預設：5m）",
        "en": "How close in time alerts must be to form one group, e.g. 5m; a unit is required (default: 5m)",
    },
    "min_score": {
        "zh": "關聯分數低於這個值就不列為相關（預設：0.3）",
        "en": "Alerts scoring below this are not listed as related (default: 0.3)",
    },
    "input": {
        "zh": "改從 JSON 檔讀告警，不查線上：告警陣列，或存下來的 Prometheus /api/v1/alerts 回應",
        "en": "Read alerts from a JSON file instead of querying: a list of alerts, or a saved Prometheus /api/v1/alerts response",
    },
    "lookback": {
        "zh": "只看這段時間內開始的告警；用 --input 時不套用（預設：24h）",
        "en": "Only look at alerts that started within this period; not applied with --input (default: 24h)",
    },
    "alertmanager": {
        "zh": "Alertmanager URL。沒給時，--prometheus 的埠是 9090 就試同主機的 9093，否則改讀 Prometheus 的告警",
        "en": "Alertmanager URL. Without it, port 9093 on the same host is tried when --prometheus uses port 9090; otherwise the alerts are read from Prometheus",
    },
    "json": {"zh": "輸出 JSON", "en": "Print JSON"},
    "markdown": {"zh": "輸出 Markdown", "en": "Print Markdown"},
    "ci": {
        "zh": "CI 模式：有含 critical 告警的群組就以結束碼 1 結束",
        "en": "CI mode: exit 1 when a group contains a critical alert",
    },
}


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------
@dataclass
class AlertEvent:
    """A single alert firing event."""

    alertname: str
    tenant: str = ""
    severity: str = "warning"
    namespace: str = ""
    starts_at: float = 0.0  # unix timestamp
    ends_at: float = 0.0
    labels: dict = field(default_factory=dict)

    @classmethod
    def from_alertmanager(cls, raw: dict) -> "AlertEvent":
        """Parse one alert of Alertmanager's /api/v2/alerts or Prometheus's
        /api/v1/alerts.

        Alertmanager names the start ``startsAt``; Prometheus names it
        ``activeAt`` (and has no end). Reading only ``startsAt`` made every
        alert read from Prometheus start at 0, which `_time_overlap` treats
        as "no overlap" — nothing ever clustered.
        """
        labels = raw.get("labels", {})
        starts_at = _parse_iso_timestamp(
            raw.get("startsAt") or raw.get("activeAt") or "")
        ends_at = _parse_iso_timestamp(raw.get("endsAt", ""))
        return cls(
            alertname=labels.get("alertname", "unknown"),
            tenant=labels.get("tenant", labels.get("namespace", "")),
            severity=labels.get("severity", "warning"),
            namespace=labels.get("namespace", ""),
            starts_at=starts_at,
            ends_at=ends_at,
            labels=labels,
        )


@dataclass
class CorrelationCluster:
    """A group of correlated alerts."""

    cluster_id: int
    window_start: float
    window_end: float
    alerts: List[AlertEvent] = field(default_factory=list)
    root_cause: Optional[AlertEvent] = None
    correlation_scores: dict = field(default_factory=dict)

    @property
    def tenant_count(self) -> int:
        return len(set(a.tenant for a in self.alerts))

    @property
    def alert_count(self) -> int:
        return len(self.alerts)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _parse_iso_timestamp(ts_str: str) -> float:
    """Parse ISO 8601 timestamp to unix epoch. Returns 0.0 on failure."""
    if not ts_str:
        return 0.0
    try:
        # Handle various ISO formats
        clean = re.sub(r"\.\d+", "", ts_str)  # strip fractional seconds
        clean = re.sub(r"Z$", "+00:00", clean)
        if "+" not in clean and "-" not in clean[10:]:
            clean += "+00:00"
        dt = datetime.fromisoformat(clean)
        return dt.timestamp()
    except (ValueError, OSError):
        return 0.0


def _time_overlap(a_start: float, a_end: float,
                  b_start: float, b_end: float, now: Optional[float] = None) -> float:
    """Compute overlap ratio between two time ranges [0.0, 1.0].

    Returns the fraction of the shorter interval that overlaps. *now* (unix
    seconds) ends a range still firing; None reads the clock.
    """
    if a_start == 0 or b_start == 0:
        return 0.0
    # Use current time as end if still firing (end=0)
    if now is None:
        now = datetime.now(timezone.utc).timestamp()
    a_end = a_end if a_end > a_start else now
    b_end = b_end if b_end > b_start else now

    overlap_start = max(a_start, b_start)
    overlap_end = min(a_end, b_end)
    overlap = max(0.0, overlap_end - overlap_start)

    shorter = min(a_end - a_start, b_end - b_start)
    if shorter <= 0:
        return 0.0
    return min(1.0, overlap / shorter)


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------
#: --input: a JSON array of alerts, an object whose ``data`` is that array,
#: or the Prometheus /api/v1/alerts answer saved as is (``data.alerts``).
#: Anything else at the top level is a caller error, named (#3445: a scalar
#: was "No alerts found", rc 0).
INPUT_DOCUMENT = _lib_input.Document("json", (list, dict))


def alerts_from_document(data) -> List[AlertEvent]:
    """The alerts of a parsed --input document (`INPUT_DOCUMENT`).

    Supports a raw array, an object wrapping it in ``data``, and the
    Prometheus API answer (``{"data": {"alerts": [...]}}``). A ``data`` of
    any other shape, or an entry that is not an object, is a named caller
    error: it used to crash with ``AttributeError`` (iterating a dict's keys).
    """
    alerts_raw = data
    where = "the document"
    if isinstance(data, dict):
        if "data" not in data:
            return []
        alerts_raw, where = data["data"], "`data`"
        if isinstance(alerts_raw, dict):
            if not isinstance(alerts_raw.get("alerts"), list):
                raise CallerError(
                    "--input: `data` is an object without an `alerts` list; "
                    "expected an array of alerts, or the Prometheus "
                    "/api/v1/alerts answer", reason="input_unreadable")
            alerts_raw, where = alerts_raw["alerts"], "`data.alerts`"
    if not isinstance(alerts_raw, list):
        raise CallerError(
            f"--input: {where} is a {type(alerts_raw).__name__}, not an array "
            "of alerts", reason="input_unreadable")
    for i, a in enumerate(alerts_raw):
        if not isinstance(a, dict):
            raise CallerError(
                f"--input: entry {i} of {where} is a {type(a).__name__}, not "
                "an alert object", reason="input_unreadable")
    return [AlertEvent.from_alertmanager(a) for a in _firing(alerts_raw)]


def _firing(alerts_raw: list) -> list:
    """*alerts_raw* without Prometheus ``pending`` alerts.

    Prometheus /api/v1/alerts lists ``state: pending`` next to ``firing``;
    a pending alert has not fired, so it is no incident to correlate.
    Alertmanager's ``status`` is an object, not a string, and is kept.
    """
    return [a for a in alerts_raw
            if not isinstance(a.get("state"), str) or a["state"] == "firing"]


def derive_alertmanager_url(prom_url: str) -> Optional[str]:
    """The Alertmanager URL guessed from *prom_url*, or None.

    Only a URL whose port is exactly 9090 is guessed from, and only the port
    changes (to 9093) — the co-located default layout. It used to be
    ``prom_url.replace(":9090", ":9093")``: a URL without that port made
    "Alertmanager" Prometheus itself, and the text anywhere in the URL was
    rewritten. Anywhere else, ``--alertmanager`` names it.
    """
    parts = urllib.parse.urlsplit(prom_url)
    try:
        port = parts.port
    except ValueError:
        return None
    if port != 9090 or not parts.hostname:
        return None
    host = parts.hostname
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    userinfo = parts.netloc.rpartition("@")[0]
    netloc = f"{userinfo}@{host}:9093" if userinfo else f"{host}:9093"
    return urllib.parse.urlunsplit(parts._replace(netloc=netloc))


def _within_lookback(alerts: List[AlertEvent],
                     lookback_secs: Optional[int]) -> List[AlertEvent]:
    """Drop alerts that started before now - *lookback_secs* (an alert whose
    start could not be read is kept: nothing says it is old)."""
    if not lookback_secs:
        return alerts
    cutoff = datetime.now(timezone.utc).timestamp() - lookback_secs
    return [a for a in alerts if a.starts_at == 0 or a.starts_at >= cutoff]


def load_alerts_from_alertmanager(prom_url: str,
                                  lookback_secs: Optional[int] = None,
                                  *,
                                  am_url: Optional[str] = None,
                                  ) -> List[AlertEvent]:
    """Load alerts from Alertmanager /api/v2/alerts endpoint.

    *am_url* (``--alertmanager``) is a source asked for: it not answering
    raises QueryError (rc 2). Without it, the URL is guessed from *prom_url*
    (`derive_alertmanager_url`) and is optional; with no guess, or when the
    guess does not answer, Prometheus /api/v1/alerts is read. Alerts that
    started more than *lookback_secs* ago are dropped (``--lookback``;
    None keeps every alert).
    """
    if am_url:
        return _within_lookback(
            [AlertEvent.from_alertmanager(a) for a in alertmanager_alerts(am_url)],
            lookback_secs)
    # The guessed Alertmanager is an optional source (#3133, owner
    # 2026-10-23): when it does not answer, say so and read Prometheus.
    guessed = derive_alertmanager_url(prom_url)
    if guessed is None:
        print(f"NOTICE: no Alertmanager URL (--prometheus {prom_url} has no port "
              "9090 to guess one from; pass --alertmanager); reading Prometheus "
              "alerts instead", file=sys.stderr)
    else:
        try:
            return _within_lookback(
                [AlertEvent.from_alertmanager(a) for a in alertmanager_alerts(guessed)],
                lookback_secs)
        except QueryError as exc:
            print(f"NOTICE: Alertmanager at {guessed} (derived from --prometheus) did not "
                  f"answer ({exc}); reading Prometheus alerts instead", file=sys.stderr)

    # Prometheus is the source asked for: not answering is rc 2 (#3133), it
    # used to be a WARN and an empty analysis at rc 0.
    return _within_lookback(
        [AlertEvent.from_alertmanager(a) for a in _firing(prometheus_alerts(prom_url))],
        lookback_secs)


def time_window_cluster(alerts: List[AlertEvent],
                        window_secs: int = DEFAULT_WINDOW_SECS
                        ) -> List[CorrelationCluster]:
    """Cluster alerts by overlapping time windows.

    Alerts that start within `window_secs` of each other are grouped together.
    Uses a greedy approach: sort by start time, extend window as new alerts join.
    """
    if not alerts:
        return []

    sorted_alerts = sorted(alerts, key=lambda a: a.starts_at)
    clusters: List[CorrelationCluster] = []
    cluster_id = 0

    current = CorrelationCluster(
        cluster_id=cluster_id,
        window_start=sorted_alerts[0].starts_at,
        window_end=sorted_alerts[0].starts_at + window_secs,
        alerts=[sorted_alerts[0]],
    )

    for alert in sorted_alerts[1:]:
        if alert.starts_at <= current.window_end:
            # Extend the window
            current.alerts.append(alert)
            current.window_end = max(
                current.window_end,
                alert.starts_at + window_secs,
            )
        else:
            # Start a new cluster
            if len(current.alerts) > 1:
                clusters.append(current)
            cluster_id += 1
            current = CorrelationCluster(
                cluster_id=cluster_id,
                window_start=alert.starts_at,
                window_end=alert.starts_at + window_secs,
                alerts=[alert],
            )

    # Don't forget the last cluster
    if len(current.alerts) > 1:
        clusters.append(current)

    return clusters


def _name_prefix(a: AlertEvent) -> str:
    return a.alertname.split("_")[0] if "_" in a.alertname else a.alertname[:6]


def score_cluster(cluster: CorrelationCluster,
                  min_score: float = MIN_CORRELATION_SCORE,
                  now: Optional[float] = None) -> None:
    """Compute pairwise correlation scores within a cluster.

    Populates cluster.correlation_scores with {"i-j": score} for pairs
    exceeding min_score, in pair order. *now* ends every alert still firing
    (None: the clock, read once here — it used to be read once per pair).

    A pair's score in [0.0, 1.0], rounded to three places:
    - Time overlap (40% weight)
    - Same namespace (30% weight)
    - Alert name prefix match (20% weight) — e.g. "MariaDB*" alerts correlate
    - Same severity (10% weight)

    W4: the name prefix is cut once per alert, not once per pair. The pairs
    stay O(k²): the report's average is a sum of per-pair rounded,
    thresholded scores in pair order, which no aggregate over the alerts
    reproduces bit for bit.
    """
    if now is None:
        now = datetime.now(timezone.utc).timestamp()
    alerts = cluster.alerts
    prefixes = [_name_prefix(a) for a in alerts]
    scores = {}
    for i, a in enumerate(alerts):
        a_prefix = prefixes[i]
        for j in range(i + 1, len(alerts)):
            b = alerts[j]
            score = 0.0
            score += 0.4 * _time_overlap(a.starts_at, a.ends_at,
                                         b.starts_at, b.ends_at, now)
            if a.namespace and b.namespace and a.namespace == b.namespace:
                score += 0.3
            if a_prefix == prefixes[j] and len(a_prefix) >= 3:
                score += 0.2
            if a.severity == b.severity:
                score += 0.1
            score = round(min(1.0, score), 3)
            if score >= min_score:
                scores[f"{i}-{j}"] = score
    cluster.correlation_scores = scores


def infer_root_cause(cluster: CorrelationCluster) -> None:
    """Infer the most likely root cause alert in a cluster.

    Heuristic: the alert with the earliest start time among the highest
    severity level is the root cause candidate.
    """
    if not cluster.alerts:
        return

    severity_order = {"critical": 0, "warning": 1, "info": 2}
    candidates = sorted(
        cluster.alerts,
        key=lambda a: (
            severity_order.get(a.severity, 99),
            a.starts_at,
        ),
    )
    cluster.root_cause = candidates[0]


def analyze_alerts(alerts: List[AlertEvent],
                   window_secs: int = DEFAULT_WINDOW_SECS,
                   min_score: float = MIN_CORRELATION_SCORE
                   ) -> List[CorrelationCluster]:
    """Full analysis pipeline: cluster → score → root cause."""
    clusters = time_window_cluster(alerts, window_secs)
    now = datetime.now(timezone.utc).timestamp()   # one instant for the run
    for cluster in clusters:
        score_cluster(cluster, min_score, now)
        infer_root_cause(cluster)
    return clusters


# ---------------------------------------------------------------------------
# Report builders
# ---------------------------------------------------------------------------
def build_report(clusters: List[CorrelationCluster],
                 total_alerts: int) -> dict:
    """Build structured JSON report."""
    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(
            timespec="seconds"),
        "total_alerts": total_alerts,
        "cluster_count": len(clusters),
        "clusters": [],
    }

    for c in clusters:
        root = None
        if c.root_cause:
            root = {
                "alertname": c.root_cause.alertname,
                "tenant": c.root_cause.tenant,
                "severity": c.root_cause.severity,
            }
        report["clusters"].append({
            "cluster_id": c.cluster_id,
            "alert_count": c.alert_count,
            "tenant_count": c.tenant_count,
            "root_cause": root,
            "alerts": [
                {"alertname": a.alertname, "tenant": a.tenant,
                 "severity": a.severity}
                for a in c.alerts
            ],
            "avg_correlation": (
                round(sum(c.correlation_scores.values())
                      / len(c.correlation_scores), 3)
                if c.correlation_scores else 0.0
            ),
        })

    return report


def format_text_report(report: dict) -> str:
    """Format human-readable text report."""
    lines = []
    lines.append("=" * 60)
    lines.append("  Alert Correlation Report")
    lines.append("=" * 60)
    lines.append(f"  Total alerts analyzed: {report['total_alerts']}")
    lines.append(f"  Correlation clusters:  {report['cluster_count']}")
    lines.append("")

    if not report["clusters"]:
        lines.append("  No correlated alert clusters found.")
        return "\n".join(lines)

    for c in report["clusters"]:
        lines.append(f"  Cluster #{c['cluster_id']} "
                     f"({c['alert_count']} alerts, "
                     f"{c['tenant_count']} tenants, "
                     f"avg score: {c['avg_correlation']:.2f})")
        if c["root_cause"]:
            rc = c["root_cause"]
            lines.append(f"    Root Cause: [{rc['severity']}] "
                         f"{rc['alertname']} (tenant: {rc['tenant']})")
        for a in c["alerts"]:
            marker = " ◄" if (c["root_cause"]
                              and a["alertname"] == c["root_cause"]["alertname"]
                              and a["tenant"] == c["root_cause"]["tenant"]) else ""
            lines.append(f"    - [{a['severity']}] {a['alertname']} "
                         f"(tenant: {a['tenant']}){marker}")
        lines.append("")

    return "\n".join(lines)


def format_markdown_report(report: dict) -> str:
    """Format Markdown report."""
    lines = []
    lines.append("# Alert Correlation Report")
    lines.append("")
    lines.append(f"- **Total alerts**: {report['total_alerts']}")
    lines.append(f"- **Clusters found**: {report['cluster_count']}")
    lines.append("")

    for c in report["clusters"]:
        lines.append(f"## Cluster #{c['cluster_id']}")
        lines.append("")
        lines.append(f"| Property | Value |")
        lines.append(f"|----------|-------|")
        lines.append(f"| Alerts | {c['alert_count']} |")
        lines.append(f"| Tenants | {c['tenant_count']} |")
        lines.append(f"| Avg Score | {c['avg_correlation']:.2f} |")
        if c["root_cause"]:
            rc = c["root_cause"]
            lines.append(f"| Root Cause | [{rc['severity']}] "
                         f"{rc['alertname']} |")
        lines.append("")
        lines.append("| Severity | Alert | Tenant |")
        lines.append("|----------|-------|--------|")
        for a in c["alerts"]:
            lines.append(f"| {a['severity']} | {a['alertname']} "
                         f"| {a['tenant']} |")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser."""
    lang = detect_cli_lang()
    h = in_lang(_HELP, lang)

    parser = ToolArgumentParser(
        description=h["desc"],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""
            Examples:
              %(prog)s --prometheus http://localhost:9090 --window 5m
              %(prog)s --input alerts.json --window 5m --json
              %(prog)s --prometheus http://localhost:9090 --min-score 0.5 --ci
        """),
    )
    add_prometheus_arg(parser)
    _lib_input.add_input(parser, "--input", "-i", decode=INPUT_DOCUMENT, metavar="FILE",
                         help=h["input"])
    parser.add_argument("--window", default="5m", metavar="DURATION",
                        help=h["window"])
    parser.add_argument("--lookback", default="24h", metavar="DURATION",
                        help=h["lookback"])
    from _lib_validation import url_type
    parser.add_argument("--alertmanager", type=url_type(empty="refuse"), metavar="URL",
                        default=None, help=h["alertmanager"])
    parser.add_argument("--min-score", type=float, default=MIN_CORRELATION_SCORE, metavar="SCORE",
                        help=h["min_score"])
    add_json_arg(parser, h["json"])
    parser.add_argument("--markdown", action="store_true",
                        help=h["markdown"])
    parser.add_argument("--ci", action="store_true",
                        help=h["ci"])
    return parser


def main():
    """CLI entry point: 告警關聯分析引擎。"""
    parser = build_parser()
    args = parser.parse_args()

    window_secs = parse_duration_seconds(args.window)
    if window_secs is None or window_secs <= 0:
        print("ERROR: Invalid --window value", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)
    lookback_secs = parse_duration_seconds(args.lookback)
    if lookback_secs is None or lookback_secs <= 0:
        print("ERROR: Invalid --lookback value", file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # Load alerts
    if args.input is not None:
        # #3415 / #3445: the path and the content judged by the lib, named.
        # `--input ''` names no file: refused there, never taken for "no
        # --input" (it queried Prometheus instead and could report rc 0).
        alerts = alerts_from_document(
            _lib_input.document(args, "input", lang=detect_cli_lang()))
    else:
        # #3528: --prometheus (judged at parse), else $PROMETHEUS_URL judged
        # here (empty = unset), else http://localhost:9090 — `--input` runs
        # never read the env, so an unusable one does not stop them.
        prom_url = prometheus_url(args.prometheus)
        alerts = load_alerts_from_alertmanager(prom_url, lookback_secs,
                                               am_url=args.alertmanager)

    if not alerts:
        print("WARN: No alerts found to analyze", file=sys.stderr)

    # Analyze
    clusters = analyze_alerts(alerts, window_secs, args.min_score)
    report = build_report(clusters, len(alerts))

    # CI gate: exit 1 if any cluster has critical root cause
    failed = args.ci and any(
        c.get("root_cause", {}).get("severity") == "critical"
        for c in report["clusters"])

    # Output. The status is spelled out at each return: the CLI-contract lint
    # reads which codes this tool can exit with from them.
    if args.json:
        # #3216: run() encodes it
        return Report(report, EXIT_VIOLATION if failed else EXIT_OK)
    if args.markdown:
        print(format_markdown_report(report))
    else:
        print(format_text_report(report))
    return EXIT_VIOLATION if failed else EXIT_OK


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
