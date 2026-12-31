---
section: Added
topic: custom-alerts
issues: []
breaking: false
created: 2026-12-31T15:47:51+00:00
---
- **應用沒有埋點，也能對 HTTP 錯誤率、延遲與資料庫呼叫延遲設自訂告警（試用）**：自己部署 OBI（OpenTelemetry eBPF Instrumentation），照 [用 eBPF 看請求錯誤與延遲](docs/integration/ebpf-request-metrics.md) 加上抓取 job，租戶就能在 `_custom_alerts` 使用 `obi_*` 指標，平台從 namespace 認租戶。OBI 不含在 chart 裡；對 CPU 與延遲的影響還沒在實機量過，先不要用在正式環境。
