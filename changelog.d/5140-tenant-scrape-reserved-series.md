---
section: Security
topic: rule-packs
issues: [5140]
breaking: true
created: 2026-12-23T21:30:00+00:00
---
- **⚠️ breaking：租戶的 exporter 不能再影響別的租戶的告警；抓租戶 exporter 的 job 要丟掉平台專用的序列名稱（[#5140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5140)）**：規則以名稱選閾值、維護、錄製結果與 `kube_*`，租戶送出同名序列就能自行進維護，或讓別的租戶收不到告警。`byo-check`／`federation-check edge` 對沒有丟棄的 job 報失敗；不叫 `tenant-exporters`、`tenant` 又由 `labelmap`、`file_sd` 或 exporter 帶進來的 job 看不到，要自己確認。**遷移**：每個這類 job 加 `metric_relabel_configs`，照抄整合文件（Operator 用 Operator 文件的 `metricRelabelings`）；同一個 job 也抓 kube-state-metrics 或平台元件的，先拆開。`container_`、`kube_`、`prometheus_`、`vector_` 等前綴會整個丟掉。另外，兩條只差某個標籤（如 `severity`、`version`）的序列以前會讓整條規則對所有租戶失敗，14 條告警、自訂告警、`TenantExporterAbsent` 等三條與 `ClickHouseRejectedConnections` 都已修正：升級規則包，並以 `compile-custom-alerts` 重編自訂告警（語意層級 6）。
