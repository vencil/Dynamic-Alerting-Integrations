---
section: Security
topic: rule-packs
issues: [5140]
created: 2026-12-23T21:30:00+00:00
---
- **⚠️ breaking：租戶的 exporter 不能再影響別的租戶的告警；抓租戶 exporter 的 job 要丟掉平台專用的序列名稱（[#5140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5140)）**：規則以名稱選閾值、維護、錄製結果與 `kube_*`，租戶送出同名序列就能自行進維護，或讓別的租戶收不到告警。`byo-check`／`federation-check edge` 沒看到丟棄步驟會失敗。**遷移**：在每個這類 job 加 `metric_relabel_configs`（Operator 是 `metricRelabelings`），照抄整合文件或失敗訊息裡的那段；若同一個 job 也抓 kube-state-metrics 或平台元件，先拆成另外的 job。`container_`、`kube_`、`prometheus_`、`vector_` 等前綴會整個丟掉。另外，`*Down` 等 14 條告警不再把序列自帶的 `severity`、`maintenance`、`alert_source`、`metric_group` 帶進來：以前兩條只差這種標籤的序列會讓整條規則失敗。自訂告警、`TenantExporterAbsent`、`TenantExporterUndeclared`、`MassExporterOutage` 與 `ClickHouseRejectedConnections` 有同樣的問題，一併修正。這些修正在規則裡：升級規則包，並以 `compile-custom-alerts` 重編自訂告警（語意層級 6，`--check` 會指出舊的編譯結果）。
