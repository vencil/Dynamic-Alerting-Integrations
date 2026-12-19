---
section: Fixed
topic: portal
issues: [4783]
created: 2026-12-13T07:55:47+00:00
---
- **portal 三份 nginx 收成同一份來源，image 版的靜態檔與資料檔不再漏送安全標頭（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：image 的 `nginx.conf` 原本在快取 location 裡各有 `add_header Cache-Control`，nginx 因此不送 CSP、`X-Content-Type-Options` 等標頭給 `.js`／`.css`／`.json`／`.yaml`。現在快取規則、SPA fallback、`/healthz` 與敏感檔阻擋都只寫在 image 的 `nginx.conf`，安全標頭只寫在它 include 的 `security-headers.conf`，`helm/da-portal` 與 `helm/tenant-api` 的 portal 容器帶的是測試守著的生成副本：資料檔（`tool-registry.yaml`、`platform-data.json` 等）一律每次重新驗證，7 天規則不標 `immutable`，三者都不再送已淘汰的 `X-XSS-Protection`。自訂 nginx 時：location 裡不要加 `add_header`，否則要把安全標頭整組重複一次。
