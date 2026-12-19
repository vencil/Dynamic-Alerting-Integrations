---
section: Changed
topic: tenant-api
issues: [4967]
created: 2026-12-19T12:00:00+00:00
---
- **`TenantApiReadHANeeded` 改量同時使用 tenant-api 的人數（platform rule pack；[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：讀寫拆分的延後觸發告警原本量 SSE 事件流的同時連線數，而沒有任何客戶端連那條事件流，這個數字恆為 0、告警永遠不會觸發。改量 `tenant_api_rate_limit_active_callers`（最近一分鐘內有請求的不同呼叫者數，以登入 email 區分、沒有身分者以來源 IP 區分）；7 天平均大於 2 且至少 150 個小時取樣點才觸發，嚴重度仍是 `info`。速率限制器關閉（`TA_RATE_LIMIT_PER_MIN=0`）時這個數字恆為 0，告警不會觸發。
