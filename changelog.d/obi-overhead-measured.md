---
section: Changed
topic: custom-alerts
issues: []
breaking: false
created: 2027-01-01T06:20:40+00:00
---
- **eBPF 請求指標可用於生產，OBI 沒在量時會通知平台**：[指南](docs/integration/ebpf-request-metrics.md)新增告警 `ObiNotMeasuring`，OBI 停掉、一直重啟，或 `up` 是 1 卻什麼都沒量時會響；OBI 還在卻沒在量時，會寫出是哪個節點；看不到的情況寫在「限制」。已經照舊版指南部署的，請重貼步驟 1 的設定檔與步驟 3 的規則。指南也補上 OBI 的 CPU、記憶體與延遲負擔，只在 CI 的虛擬機上量過。資料庫呼叫的指標只供查問題、不要拿來告警：OBI 會漏計成功的查詢；照舊版範例設了 `pg_p99` 的請移除。
