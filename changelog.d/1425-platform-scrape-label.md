---
section: Changed
topic: exporter
issues: [1425, 4488]
breaking: true
created: 2026-10-31T02:55:58+00:00
---
- **平台元件改依 Service label 被 Prometheus 探索；threshold-exporter 的 NetworkPolicy 改由 chart 渲染（breaking，[#1425](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1425)）**：threshold-exporter、Vector、tenant-api 的 Service 帶 `dynamic-alerting.io/scrape: platform`，新 job `platform-components` 在所有 namespace 依此收錄並寫入 `namespace` label（自寫 job 也要，lint 會擋；[#4488](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4488)）；`monitoring-components` 只剩 `monitoring` 的原始 manifest，`tenant-exporters` 不再收帶此 label 的 Service。exporter 的 NetworkPolicy（`threshold-exporter-ingress`／`-egress`）入站預設只限 metrics port、不限來源（`networkPolicy.allowExternal: true`）；要隔離就設 `false` 並填你 scraper 的 `prometheusNamespace` 與 `prometheusPodLabels`。⚠️ 遷移順序：先升級三個 chart 帶上 label，再照 `k8s/03-monitoring/configmap-prometheus.yaml` 改 Prometheus job——反過來做，`tenant_api_*`、`vector_*` 告警沒有 absent 守衛，會靜默失效。舊的 `allow-threshold-exporter-*` 請刪除。⚠️ 任何 namespace 帶此 label 的 Service 都會被收錄：租戶若有建 Service 權限，請以 admission／RBAC 限制此 label。
