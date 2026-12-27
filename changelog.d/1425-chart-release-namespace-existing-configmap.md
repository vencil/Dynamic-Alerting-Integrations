---
section: Changed
topic: exporter
issues: [1425]
breaking: true
created: 2026-10-30T12:35:08+00:00
---
- **threshold-exporter chart：資源改落在 release namespace（breaking，[#1425](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1425)）**：Deployment、Service、PDB、ServiceMonitor 改用 `{{ .Release.Namespace }}`；以前寫死 `monitoring`，`helm install -n obs` 的資源仍落在 monitoring。⚠️ 遷移：以 `-n` 非 monitoring 安裝的既有 release，升級後資源搬進 release namespace：Helm 先在新 namespace 建立、最後才刪舊 namespace 那份，期間兩份短暫並存（會短暫重複 series）。Prometheus 探索與 NetworkPolicy 改為跟著 release 走，見 #1425 的平台 scrape label 片段。chart 不再產生 ConfigMap，conf.d 以切片掛載（見 [#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477) 的條目）。
