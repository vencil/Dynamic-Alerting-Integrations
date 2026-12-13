---
section: Fixed
topic: portal
issues: [4783]
created: 2026-12-13T07:55:47+00:00
---
- **portal 三份 nginx 的快取策略統一，image 版的靜態檔與資料檔不再漏送安全標頭（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：da-portal image 的 `nginx.conf` 在 7 天快取與 JSON/YAML 的 location 裡各有自己的 `add_header Cache-Control`，nginx 因此不送伺服器層的 CSP、`X-Content-Type-Options` 等標頭給所有 `.js`／`.css`／`.json`／`.yaml` 回應；現在只用 `expires` 設快取，標頭照常送出。`helm/da-portal` 的 JSON 原本快取 1 小時、YAML 未設，現在三份（image、`helm/da-portal` 含 `customData`、`helm/tenant-api` 的 portal 容器）的 `tool-registry.yaml`、`platform-data.json` 等資料檔一律每次重新驗證（`expires -1`），換資料立即生效；7 天規則不再標 `immutable`（它也會命中檔名不帶內容 hash 的檔）。`helm/da-portal` 拿掉 `.html` 的 1 小時規則，與另兩份相同。自訂 nginx 時：location 裡不要加 `add_header`，否則要把安全標頭整組重複一次。
