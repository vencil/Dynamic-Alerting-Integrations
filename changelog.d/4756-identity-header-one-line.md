---
section: Security
topic: tenant-api
issues: [4756]
created: 2026-12-13T00:33:59+00:00
---
- **tenant-api 的身分標頭只收一行（tenant-api；[#4756](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4756)）**：Unix socket 上的 email、groups 與 `claim_headers` 標頭，同一個名稱出現兩行以上就不採用：email 視為沒有身分（401；`--dev-bypass-auth` 下改注入開發身分），groups 視為沒有群組，claim 不載入，並記一筆 warn log 點名標頭與行數。以前 email 與 groups 取第一行（claim 本來就拒收多行）。隨附的 oauth2-proxy 會刪掉客戶端送來的同名標頭、把多值併成一行，正常部署不受影響；它唯一不合併的是 `Set-Cookie`，oauth2-proxy 設定拿它承載身分時 tenant-api 啟動即拒絕（改用如 `X-Forwarded-Groups`）；只有在 oauth2-proxy 與 tenant-api 之間還有一跳附加同名標頭時，那一跳轉來的值才不再被當成身分。
