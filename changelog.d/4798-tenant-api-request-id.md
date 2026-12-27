---
section: Changed
topic: tenant-api
issues: [4798]
breaking: true
created: 2026-12-13T12:44:22+00:00
---
- **⚠️ breaking：tenant-api 不再沿用客戶傳入的 `X-Request-ID`（tenant-api；[#4798](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4798)）**：進到 router 的每個請求，id 一律由 tenant-api 隨機產生（26 字元），回應標頭、log 的 `request_id` 與錯誤封包是同一個值（net/http 路由前自己回的 400／431 不帶）。以前請求帶了 `X-Request-ID` 就照用（兩行取第一行、長度不限），呼叫端能決定自己的請求在 log 裡叫什麼，也能沿用別的請求的 id；自產的 id 還帶 pod 的 hostname。客戶端的 correlation ID 請記在自己的 log，與回應的 `X-Request-ID` 並列。chi 的 `middleware.RequestID` 與 `RealIP` 改由 golangci forbidigo 擋下。
