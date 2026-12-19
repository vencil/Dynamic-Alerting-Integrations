---
section: Changed
topic: tenant-api
issues: [4967]
created: 2026-12-19T06:47:11+00:00
---
- **tenant-api 註解改寫成現況，並以 lint 禁止開發歷程；文件不再以行號引用 Go 程式碼（[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：OpenAPI 文件裡 `BatchResponse` 的 `pr_url`、`pr_number`、`message` 說明拿掉 `v2.6.0:` 前綴；QUICKSTART 的 `/api/v1/me` 範例補上一定會輸出的 `accessible_environments`、`accessible_domains`。新增 hook `tenant-api-comment-history`：tenant-api 的 Go 註解不得再寫 PR 序號、`Pre-PR`、`Cycle N`、Phase／Track 代號或版號標籤；交代不變式的票號照留。hook `doc-k8s-refs` 另檢查 `docs/` 以檔名加符號引用 Go 程式碼，`x.go:123`、`x.go` L123、`#L123` 一律擋下。
