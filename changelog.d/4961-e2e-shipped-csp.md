---
section: Changed
topic: portal
issues: [4961]
created: 2026-12-18T16:45:51+00:00
---
- **E2E 在 portal 出貨的 CSP 下執行，有違規即失敗（tests/e2e；[#4961](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4961)）**：所有 spec 改從 `tests/e2e/fixtures/portal-test.ts` 取得 `test`，它從 `components/da-portal/security-headers.conf` 讀出 CSP（讀不到即失敗）、加在每個文件回應上，並收集 `securitypolicyviolation` 與 CSP 的 console 錯誤，測試結束時有任何一筆就失敗。過去沒有任何瀏覽器測試套用過這份 CSP，被它擋下的改動（外部 `fetch`、`blob:` worker、`eval` 等）只會在正式部署靜默壞掉。新 reporter `csp-guard` 讓沒經過這個 fixture 而通過的測試整輪失敗，ESLint 另擋 spec 直接 import `@playwright/test`。
