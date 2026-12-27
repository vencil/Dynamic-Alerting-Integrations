---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-27T07:32:32+00:00
---
- **VictoriaMetrics 頁改成照做的步驟（[#5234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5234)）**：[接上 VictoriaMetrics](docs/integration/victoriametrics-integration.md) 分成抓指標、載入規則、監控 vmalert、驗證四步，後面一張表列出和 Prometheus 的差異。更正三件事：閾值由 vmagent 抓進 VM，threshold-exporter 不會自己寫入；叢集版的查詢網址是 vmselect，不是 vmstorage；vmalert 用預設的 `-datasource.queryStep` 時，抓取中斷的容忍時間和 Prometheus 一樣是 5 分鐘，不會提早。新增：規則包裡兩條監控 Prometheus 自己的告警在 VM 上不會響，附上 vmalert 用的替代規則。這些設定與 5 分鐘的行為由每晚的真 VM 測試驗證。
