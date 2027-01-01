---
section: Added
topic: custom-alerts
issues: []
breaking: false
created: 2026-12-31T15:47:51+00:00
---
- **應用沒有埋點，也能對 HTTP 錯誤率、延遲與資料庫呼叫延遲設自訂告警**：自己部署 OBI（OpenTelemetry eBPF Instrumentation），照 [用 eBPF 看請求錯誤與延遲](docs/integration/ebpf-request-metrics.md) 加上抓取 job，租戶就能在 `_custom_alerts` 使用 `obi_*` 指標，平台從 namespace 認租戶。OBI 不含在 chart 裡；對 CPU 與延遲的影響寫在同一頁，只在 CI 的虛擬機上量過。還沒正式發布：OBI 停掉或還在分析時，錯誤率與延遲告警不會響，不要當成唯一的告警來源。**自備 Prometheus 的平台升級後要做一件事**：抓租戶 exporter 的 job 要多擋 `obi_` 開頭的名稱，把 `metric_relabel_configs` 換成 [BYO Prometheus 整合](docs/integration/byo-prometheus-integration.md) 的最新範例；換之前 `da-tools byo-check` 與 `federation-check edge` 的保留名稱檢查會失敗。
