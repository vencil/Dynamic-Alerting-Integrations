---
section: Added
topic: routing
issues: []
created: 2026-12-27T00:30:00+08:00
---
- **tenant-api 可以讀寫租戶的通知路由**：新增 `GET`／`PUT /api/v1/tenants/{id}/routing`。`GET` 回租戶檔自己寫的 `_routing_profile` 與 `_routing`、產生器合併後的結果、不寫時會繼承到什麼、能引用哪些 profile；憑證一律不出現明文，寫出來的憑證換成標記，原樣送回就保留原值。`PUT` 整份取代這兩個鍵並保留其餘內容與註解，收不收由產生器判定。產生器容器的 `POST /v1/validate` 多一個可省略欄位 `explain`；`GET` 需要認得它的產生器映像，較舊的回 503 `generator_too_old`。
