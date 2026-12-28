#!/usr/bin/env python3
"""check_alert.py — Check Prometheus alert state for a specific tenant.

Usage:
  # 本地開發 (透過 port-forward)
  kubectl port-forward svc/prometheus 9090:9090 -n monitoring &
  python3 check_alert.py HighConnectionCount db-a

  # 叢集內執行 (K8s Job / Pod)
  python3 check_alert.py HighConnectionCount db-a \
    --prometheus http://prometheus.monitoring.svc.cluster.local:9090

  # 多叢集 (Thanos / VictoriaMetrics)
  python3 check_alert.py HighConnectionCount db-a \
    --prometheus http://thanos-query.monitoring.svc:9090

Returns JSON: {"alert", "tenant", "state": "firing"|"pending"|"inactive"}

需求:
  - Prometheus Query API 必須可從腳本執行位置存取
    * 叢集內: K8s Service (http://prometheus.monitoring.svc.cluster.local:9090)
    * 叢集外: port-forward 或 Ingress
    * 多叢集: Thanos Query / VictoriaMetrics 等統一查詢端點亦可
"""
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))
from _lib_i18n import i18n_text  # noqa: E402
from _lib_io import add_prometheus_arg, prometheus_url  # noqa: E402
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
# #3133: the alerts are read by the lib; an answer that is not one raises
# QueryError (rc 2) — never "inactive".
from _lib_prometheus import QueryError, prometheus_alerts  # noqa: E402
from _lib_exitcodes import CallerError, Report  # noqa: E402
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)


def check_alert(alert_name, tenant, prom_url) -> Report:
    """The alert's state as the document for run() to encode (#3216)."""
    try:
        alerts = prometheus_alerts(prom_url)
    except QueryError as err:
        # #452: cannot reach Prometheus = caller/env error. #3617: stderr
        # only — it was a {"error": …} document on stdout.
        raise CallerError(f"cannot read Prometheus alerts ({prom_url}): {err}",
                          "prometheus_unreadable") from err

    # 過濾出符合 Alert Name 且包含特定 Tenant 標籤的警報
    matched_alerts = []
    for a in alerts:
        labels = a.get('labels', {})
        # 檢查 alertname
        if labels.get('alertname') != alert_name:
            continue
        # 檢查 tenant (可能存在於 tenant 或 instance 標籤中)。整個 label 值
        # 相等才算：以前還有 `tenant in str(labels)` 的子字串比對，
        # `tenant-1` 會吃到 `tenant-10`（或任何含它的 label）的告警。
        if labels.get('tenant') == tenant or labels.get('instance') == tenant:
            matched_alerts.append(a)

    if not matched_alerts:
        return Report({"alert": alert_name, "tenant": tenant, "state": "inactive"})

    # 找出最嚴重的狀態 (firing > pending)
    states = [a.get('state') for a in matched_alerts]
    if 'firing' in states:
        final_state = 'firing'
    elif 'pending' in states:
        final_state = 'pending'
    else:
        final_state = 'unknown'

    return Report({
        "alert": alert_name,
        "tenant": tenant,
        "state": final_state,
        "details": [{"state": a.get('state'), "activeAt": a.get('activeAt')} for a in matched_alerts]
    })


def main():
    """CLI entry point."""
    parser = ToolArgumentParser(
        description=i18n_text("查詢某個租戶的某條告警目前的狀態",
                              "Check Prometheus alert state for a specific tenant"),
    )
    parser.add_argument("alert_name", help=i18n_text(
        "告警名稱，例如 MariaDBHighConnections", "Alert name, e.g. MariaDBHighConnections"))
    parser.add_argument("tenant", help=i18n_text("租戶 ID", "Tenant ID"))
    add_prometheus_arg(parser)
    # #452: this tool emits JSON by design (callers parse stdout
    # as JSON). --json is the default and is accepted explicitly so the
    # documented
    # `da-tools check-alert ... --json | jq` idiom works and matches the
    # convention required of new subcommands (see dev-rules.md).
    add_json_arg(parser, i18n_text(
        "輸出 JSON。本來就只輸出 JSON，這個旗標只為相容而保留",
        "Print JSON. The output is JSON either way; the flag is kept for compatibility"),
        default=True)
    args = parser.parse_args()
    return check_alert(args.alert_name, args.tenant, prometheus_url(args.prometheus))


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
