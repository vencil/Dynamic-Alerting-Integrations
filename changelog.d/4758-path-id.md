---
section: Changed
topic: tenant-api
issues: [4758, 4870]
breaking: true
created: 2026-12-13T00:50:00+00:00
---
- **⚠️ breaking：tenant-api 的路徑參數只有一種讀法（tenant-api；[#4758](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4758)、[#4870](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4870)）**：每條路由宣告它的每個路徑參數是讀取的租戶、寫入的租戶、group、saved view 或照原樣查表的 key（群組成員路由的 `{tenant}`：加入照寫入規則、移除照讀取規則），值恰好解碼一次、依種類驗過才往下走，不合就 400、訊息以 `path parameter {name}:` 點名參數，且先於 401／403（只看字串、不讀資料；`/audit` 兩條例外，見下）。以前 `GET /tenants/{id}/metrics` 不驗 id，`..` 照樣查 Prometheus；客戶端自行編碼的字元（`%5Fdefaults`、`%2E%2E`）以前照字面處理、`%20` 卻會解碼，同一個 id 兩種寫法得到兩種答案，現在一律先解碼。`/audit` 兩條路由的平台管理者門檻改在 id 與 query 檢查之前，門檻以下的呼叫者不論送什麼都拿同一個 403（以前送錯 query 名稱拿 400）。
