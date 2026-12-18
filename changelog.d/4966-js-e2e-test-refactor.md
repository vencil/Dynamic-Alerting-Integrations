---
section: Changed
topic: ci
issues: [4966, 4969, 4970]
created: 2026-12-18T17:20:36+00:00
---
- **Portal Vitest 與 Playwright E2E 測試重整（tests/e2e、tools/portal/tests；[#4966](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4966)）**：E2E 的 tenant-api mock 收斂到 `fixtures/tenant-api.ts` 的 `mockTenantApi`，回應依 swagger 驗證（與 Vitest 的 `apiFixture` 共用）；刪除沒有呼叫端的 `test-helpers.ts`／`mock-data.ts`。原本對 Hub 首頁斷言、什麼都沒測到的 batch-operations、group-management、auth-flow 改成真的操作 tenant-manager。固定等待改成條件等待，Vitest 的實際 sleep 改用 fake timers。Portal server 改由 `playwright.config.ts` 的 `webServer` 啟動，CI 不再另起。找到的兩個產品缺陷以 `test.fixme` 標記：[#4969](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4969)、[#4970](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4970)。
