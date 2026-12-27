---
section: Changed
topic: tenant-api
issues: [4842]
breaking: true
created: 2026-12-14T17:00:00+00:00
---
- **⚠️ breaking：dev bypass 只替 `Host` 是本機名稱的請求補身分（tenant-api／try-local；[#4842](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4842)）**：`--dev-bypass-auth`（`TA_DEV_BYPASS_AUTH`）開著時，只有 `Host` 是 `localhost`、`localhost` 底下的名稱、`127.0.0.0/8` 或 `::1` 的請求會拿到開發身分（去掉 port、不分大小寫、容許一個結尾的點；只讀 `Host`，不讀 `X-Forwarded-Host`／`Forwarded`）；其他 `Host` 照沒有身分的請求回 401 `UNAUTHORIZED`，並記一行 WARN `dev bypass: non-loopback Host, no identity injected`。理由：旁路不需要 cookie，別的網站把網域改解析到 `127.0.0.1`（DNS rebinding）後與本機 API 同源，原本能以開發管理員讀寫；那時唯一仍指向攻擊者的是瀏覽器照 URL 填的 `Host`。影響：用區網 IP 或自訂 hosts 名稱開 try-local 的 portal 會拿到 401，改用 `localhost`、`127.0.0.1` 或 `*.localhost`。正式部署（oauth2-proxy 登入）不受影響。ADR-303 加第 5 層，標題改為 Five-Layer Containment；`try-local/smoke.sh` 加反向檢查。
