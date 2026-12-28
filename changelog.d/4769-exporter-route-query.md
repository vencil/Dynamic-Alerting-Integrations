---
section: Changed
topic: exporter
issues: [4769]
breaking: true
created: 2026-12-13T06:09:34+00:00
---
- **⚠️ breaking：threshold-exporter 的路由與 query 一張表宣告，query 與 tenant-api 同一種讀法（threshold-exporter、tenant-api；[#4769](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4769)）**：`/api/v1/*` 的 query 經新的 `pkg/strictquery` 判讀：無法解析、同名出現兩次、路由沒宣告的參數，回 400 `text/plain`。`/api/v1/config` 的 `?at=` 不是 RFC 3339 時間（含空值）回 400，以前改用現在時間照樣輸出整頁。`/api/v1/config` 以前任何方法都回 200，現在只收 `GET`／`HEAD`，其他回 405；`/simulate` 的 405 不再是 JSON。tenant-api 的 query 判讀改用同一個套件。
