---
section: Changed
topic: tenant-api
issues: [4802]
breaking: true
created: 2026-12-13T18:00:00+00:00
---
- **⚠️ breaking：query 參數的值依路由宣告的型別判讀，空值回 400（tenant-api、threshold-exporter；[#4802](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4802)）**：每條路由在註冊處以 `handler.WithQuery` 宣告每個 query 參數的型別（`pkg/strictquery`：整數附範圍、列舉、布林、文字、樣式、RFC 3339 時間、租戶 id），值在 handler 之前判，handler 只拿判讀過的型別值。行為改變：宣告的參數若出現，空值回 400——`GET /prs?tenant=`（以前列出全部）、`GET /tenants/{id}/metrics?q=`（以前空前綴＝全部）、`?async=`（以前同步執行）、`/tenants/search` 的 search 的各參數、access report 的 `?view=`／`?include=` 都是；整數只收 `0` 或不以 0 開頭的十進位（`page_size=%2B10`、`offset=007`、`offset=-0` 以前照收；`offset` 超過 2147483647 回 400，以前 int 範圍內照收、超出結果數回空頁）；`/tenants/search` 的文字篩選不再去頭尾空白（`tag=%20critical%20` 以前等於 `critical`）；`GET /prs?tenant=` 依讀取租戶的規則驗 id（`../x` 以前回 200 空列表）；`GET /federation/tokens` 缺 `tenant_id` 的 400 訊息改為 `query parameter "tenant_id" is required`；參數層級的 400 訊息以 `query parameter "<name>"` 起頭。OpenAPI 的 query 參數改由路由宣告生成（`make api-docs`）。portal 的租戶搜尋自行去掉 `q` 的頭尾空白。exporter 的 `?at=` 空值訊息改為 `query parameter "at" is empty`。
