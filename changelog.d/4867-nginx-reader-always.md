---
section: Fixed
topic: ci
issues: [4867]
created: 2026-12-15T00:00:00+00:00
---
- **portal nginx 設定的守衛改照 nginx 的方式讀 `add_header` 與跳脫字元（[#4867](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4867)）**：沒寫 `always` 的 `add_header`，nginx 只在 200、201、204、206、301、302、303、304、307、308 送出，錯誤頁（例如 404）不帶。守衛原本不分狀態碼，把 `components/da-portal/nginx.conf` 任一安全標頭的 `always` 拿掉時照樣通過；現在 CSP、X-Content-Type-Options、X-Frame-Options、Referrer-Policy、Permissions-Policy、Strict-Transport-Security 都在 200 和 404 各檢查一次，拿掉就紅，值是空字串（nginx 不送）也算缺。設定檔裡的 `\t`、`\r`、`\n`、`\"` 不論在引號內外都照 nginx 讀成對應字元。CSP 裡的 `report-uri`／`report-to`，以及另設的 `Content-Security-Policy-Report-Only` 標頭，會把報告送到守衛讀不到的目的地，現在直接判失敗。
