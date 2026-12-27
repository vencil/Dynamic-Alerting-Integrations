---
section: Changed
topic: tenant-api
issues: [4733]
breaking: true
created: 2026-12-12T12:53:15+00:00
---
- **⚠️ breaking：tenant-api 的 URL query 參數只有一種讀法（tenant-api；[#4733](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4733)）**：每條路由宣告自己收哪些參數，不讀參數的路由不收任何參數。沒宣告的名稱（含只差大小寫的）、同一個名稱出現兩次、無法解析的 query（`;` 分隔、`%zz` 這類壞跳脫）一律回 400；前兩種的訊息點名參數，例如 `query parameter "veiw" is not a parameter here (parameters: include, view)`；`?async=` 只收 `true`／`false` 或留空。以前這些不報錯：`?veiw=redacted`、`?View=redacted`、`?view=full&view=redacted`、`?view=redacted;view=full` 都拿到完整的 access report，`?enviroment=prod` 搜出全部租戶，`GET /tenants?environment=prod` 照樣回全部租戶，`async=1` 靜默改成同步執行。portal、`scripts/` 的工具與 helm probe 送出的參數都在宣告內，不受影響。
