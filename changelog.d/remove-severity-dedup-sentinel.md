---
section: Removed
topic: rule-packs
issues: []
breaking: true
created: 2026-12-25T09:30:00+00:00
---
- **⚠️ breaking：刪除告警 `TenantSeverityDedupEnabled`（rule-packs）**：它只顯示「這個租戶開著嚴重度去重」，不通知任何人，也不參與抑制；去重預設開啟，所以每個租戶都常駐觸發一則。去重的行為不變。要看哪些租戶開著，改用 `user_severity_dedup{mode="enable"}` 指標或 Grafana Platform Dashboard 的 Tenant State Overview 表格（Dedup Enabled 只顯示總數）。外部 Alertmanager 設定若寫了 `alertname="TenantSeverityDedupEnabled"` 的 matcher，請一併移除。
