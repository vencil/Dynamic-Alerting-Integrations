---
section: Changed
topic: vector
issues: [4592]
created: 2026-12-06T09:30:00+00:00
---
- **租戶日誌投影：放行與被擋的稽核列分開計額度（helm；[#4592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4592)）**：federation-gateway（0.10.3）的稽核列多一個 `admitted` 欄位，請求通過每租戶限流時為 `"true"`。Vector（0.16.1）的 `tenant_fair` 依 `account_id` 加上這個類別分兩份額度，所以租戶自己被 429 擋下的洪水不會再把它放行請求的紀錄擠出租戶副本。類別不寫進租戶的列。每租戶最壞情況變成兩倍（`2 × tenantProjectionRatePerTenant`／分）。gateway 未升級時，所有列都算「被擋」，等同原本的單一額度。
