---
section: Changed
topic: tenant-api
issues: [4800]
breaking: true
created: 2026-12-13T12:31:09+00:00
---
- **⚠️ breaking：custom-alerts 的 base hash 改走 `X-DA-Base-Hash` 標頭（tenant-api、portal；[#4800](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4800)）**：`PUT /api/v1/tenants/{id}/custom-alerts` 的 body 只剩 `custom_alerts`，base hash 改為必填的 `X-DA-Base-Hash` 標頭，與 `PUT /tenants/{id}`、`/diff`、`/validate` 同一個讀取器；body 仍帶 `base_hash` 回 400（未知欄位）。以前格式錯的 hash 回 409，現在回 400。標頭值不再 TrimSpace：前後的 NBSP、U+3000 回 400（HTTP/1.x 的空格與 tab 由 net/http 先去掉；HTTP/2 不去，任何前後空白都回 400）。portal 的 custom-alerts 編輯器已改送標頭。
