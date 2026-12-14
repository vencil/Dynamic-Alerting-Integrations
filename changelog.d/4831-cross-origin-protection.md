---
section: Changed
topic: tenant-api
issues: [4831]
created: 2026-12-14T16:00:00+00:00
---
- **⚠️ breaking：瀏覽器跨來源的非安全請求回 403（tenant-api；[#4831](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4831)）**：router 套 Go 標準庫的 `net/http.CrossOriginProtection`，`GET`／`HEAD`／`OPTIONS` 以外的請求若 `Sec-Fetch-Site` 不是 `same-origin`／`none`，或沒有它而 `Origin` 的 host 不是請求的 `Host`，在路由之前回 403 `CROSS_ORIGIN_REFUSED`（新錯誤碼，處理方式 `fix_request`；不存在的路徑也是 403）。兩個標頭都沒有的請求（curl、da-tools 等非瀏覽器）照常；不設信任來源。理由：session cookie 的 `SameSite=lax` 擋不到同網域的其他子網域，`none` 擋不到任何網站（不設則視瀏覽器，Firefox、Safari 同 `none`），try-local 的 dev bypass 不需要 cookie。純 HTTP、非 localhost 的部署靠 `Origin` 對 `Host` 判斷，應走 HTTPS。`GET /api/v1/events` 不再帶 `Access-Control-Allow-Origin: *`。
