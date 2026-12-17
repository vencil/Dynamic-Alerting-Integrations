---
section: Added
topic: tenant-api
issues: [716]
created: 2026-12-16T00:30:00+00:00
---
- **租戶可自查版本閾值是否生效：`GET /api/v1/tenants/{id}/versions`（tenant-api；[ADR-024](docs/adr/024-version-aware-threshold-via-dimensional-label.md)；[#716](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/716)）**：回 `declared`（exporter 實際送出的版本閾值版本，讀 Prometheus 的 `user_threshold`）、`observed`（Pod 現在帶的版本）、`orphaned`（有閾值沒 Pod）、`missing`（有 Pod 沒自己的閾值），以及原因碼 `version_data`：`present`／`no_pods`／`pod_labels_absent`（kube-state-metrics 沒送 Pod label，版本閾值全不生效）／`pods_unversioned`／`prometheus_unavailable`。只有 `present` 才判孤兒與缺漏。讀取權限、伺服器組的租戶 matcher 與全域限流同 `/metrics`；Prometheus 失敗回 200 加原因碼而不是 502，沒設 `--federation-prometheus-url` 回 503。用法見 [version-aware-thresholds §5](docs/scenarios/version-aware-thresholds.md)。
