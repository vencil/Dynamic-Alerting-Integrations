---
section: Changed
topic: vector
issues: [4592]
created: 2026-12-06T09:30:00+00:00
---
- **租戶日誌投影：gateway 標記為放行的稽核列另計一份額度（helm；[#4592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4592)）**：federation-gateway（0.10.3）的稽核列多一個 `admitted` 欄位，請求通過每租戶限流時為 `"true"`。Vector（0.16.1）的 `tenant_fair` 依 `account_id` 加上這個標記分兩份額度：帶標記的列一份、沒帶的一份，分流看標記而不是 HTTP 狀態碼（通過限流後才被並行上限擋下的 429 仍帶標記，算放行額度），所以租戶被限流器擋下的洪水不會再把它放行請求的紀錄擠出租戶副本。額度以 Vector 處理的時間計，所以只對即時流量成立：Vector 停機後從 checkpoint 一次讀回的積壓仍可能超過額度。類別不寫進租戶的列。每租戶最壞情況的長期平均變成兩倍（`2 × tenantProjectionRatePerTenant`／分）；兩份額度各可先突發 `tenantProjectionRatePerTenant` 列，所以第一分鐘內最多約為它的 4 倍。gateway 未升級時，所有列都算「被擋」，等同原本的單一額度。
