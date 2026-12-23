---
title: "tests/e2e — Playwright E2E 起手式（深入版）"
purpose: |
  Playwright spec 作者的速查：tag 怎麼選、fixture 怎麼用、新 spec 從哪裡開始。
  父 README（tests/README.md）回答「我要寫什麼測試該擺哪」；本檔回答
  「進到 tests/e2e/ 後，怎麼下手」。
audience: [contributors, ai-agent]
lang: zh
---

# tests/e2e — Playwright E2E 起手式（深入版）

父 README：[`tests/README.md`](../README.md)。先看父檔的決策樹（測試擺哪、CI 對應、跑法 cheat sheet）；本檔處理進到 `tests/e2e/` 之後的細節：tag 語意、fixture 契約、新 spec 模板、TRK 回歸編號制度。

## 組成

- chromium-only smoke + 互動
- **fixtures**（`fixtures/`）：各自做什麼見下方〈Fixture contracts〉；清單以 `ls fixtures/` 為準
- **規範 tag**：`@critical` / `@visual`
- **a11y 是預設 gate**：`runToolSmokeChecks` 預設 `allowedNonCriticalViolations: 0` + `skipA11y: false`

## Tag taxonomy（測試標籤語意）

掛在 `test.describe(..., '<title> @<tag>')` 上。本目錄目前**只有兩個有效 tag**：

| Tag | 語意 | 使用時機 | 跑的指令 |
|-----|------|---------|---------|
| `@critical` | smoke + sanity 主要互動 + regression 防線；CI 必跑 | 工具的「載入 + 主要互動鏈路 + 回歸防線」 | `npm run test:critical` 或預設 `npm test` |
| `@visual` | pixel-diff baseline | `toHaveScreenshot()` 比對；只能在 Linux baseline 平台跑 | `npm run test:visual`（基線更新 `test:visual:update`） |

`npm test` 不篩 tag：`@critical`、`@visual` 與沒掛 tag 的 spec **全部**都跑（`package.json` 的 `test` 與 `playwright.config.ts` 都沒有 grep）；`test:critical`／`test:visual` 才只跑該 tag。寫新 spec 時：

- portal 工具的 smoke + 主要互動 → **`@critical`**
- 鎖視覺基線 → 寫進 `visual.spec.ts`（不要新開 file），`@visual` tag
- diagnostic 自我測試 / error boundary 等基礎設施驗證 → 不掛 tag（仍會被 default run 跑到）

⛔ 不要發明新 tag。如果要分流（例如 `@slow` / `@nightly`），先在這個 README 註冊語意。

## Fixture contracts（每個 fixture 做什麼、不做什麼）

| Fixture | API | 做什麼 | 不做什麼 |
|---------|-----|--------|----------|
| `portal-test.ts` | `test`／`expect`，以及 `@playwright/test` 的其餘一切（原樣轉出） | 每個頁面都套上 `components/da-portal/security-headers.conf` 出貨的 CSP（只加在文件回應）；有 `securitypolicyviolation` 或 CSP 的 console 錯誤，測試結束時就失敗（[#4961](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4961)） | 不涵蓋 spec 自己 `browser.newContext()` 開的 context（要用就呼叫 `guardContext()`）；不送 CSP 以外的安全標頭 |
| `portal-tool-smoke.ts` | `loadPortalTool(page, key)` | navigate 到 `../assets/jsx-loader.html?component=<key>`，等 `document.title` mount + `networkidle` | 不 mock API；不點任何按鈕；不等特定 testid |
| | `runToolSmokeChecks(page, opts)` | title regex match + 無 "Failed to load" + axe WCAG 2.1 AA（**0 critical violations** 預設嚴格 gate） | 不測互動；不測 form submission |
| | `assertNoAbsoluteRootHrefs(page)` | 找出 `href="/foo"` 樣式的絕對根路徑（TRK-104 風險） | 不檢查 fragment / external link |
| `axe-helper.ts` | `checkA11y(page, opts)` | 跑 axe-core WCAG 2.1 AA scan，回傳 `violations` | 不自動 fail；caller 自己決定 budget |
| | `waitForPageReady(page, sel?)` | 等 networkidle + 可選的 selector visible（CI Python http.server 慢需要） | 不等 React mount 完成 |
| `diagnostic-matchers.ts` | `toBeVisibleWithDiagnostics()` Playwright matcher | element 找不到時 dump 所有 `[data-testid]` 與 `aria-label` 到失敗訊息（見 testing-playbook §LL §11 cold-start） | 不取代 `toBeVisible`；只在 cold-start 風險點用 |
| `tenant-api.ts` | `mockTenantApi(page, { tenants, me, views, groups })` | 代答 tenant-manager 掛載時的 GET（search / me / views / groups），每個答覆先經 `tools/portal/tests/helpers/api-fixture.ts` 以 swagger 驗證（與 Vitest 同一套）；回傳各端點收到的 URL | 不代答寫入端點：spec 自己 `page.route` + `fulfillApi(route, <definition>, reply)`（同樣驗證） |
| | `loadTenantManager(page, query?)` | `loadPortalTool(page, 'tenant-manager', query)` 後等到離開載入畫面 | 不 mock API |
| | `tenantSummary(id, overrides)` / `searchPage(items)` / `errorReply(status, code)` / `raw(status, body)` / `WRITER_ME` | 組答覆；`raw()` 是唯一不驗證的出口，留給「故意不是 tenant-api 的答覆」 | — |

⛔ **每支 spec 都從 `./fixtures/portal-test` import，不直接 import `@playwright/test`。** 規則由 `reporters/csp-guard.ts` 在執行期判定：有任何通過的測試沒經過這個 fixture，整輪就失敗；`eslint.config.mjs` 的 `no-restricted-imports` 只是 commit 時的提早提醒。

**選擇順位**：portal JSX 工具 spec → 先用 `loadPortalTool` + `runToolSmokeChecks`；只有需要 URL 參數 / 多步互動時再下放到 raw `page.goto`。

## 新 portal 工具 smoke spec 模板

**最小可運行 spec**（套上 `runToolSmokeChecks` 等於同時拿到 a11y gate + 404 sentinel）：

```typescript
import { test } from './fixtures/portal-test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('<Tool Display Name> @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, '<tool-registry-key>');
    await runToolSmokeChecks(page, {
      // Optional: title regex (omit if tool has no consistent title contract)
      expectedTitleMatch: /<keyword from tool>/i,
    });
  });

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, '<tool-registry-key>');
    await assertNoAbsoluteRootHrefs(page);
  });
});
```

加互動測試（fill / click）時繼續放在同一個 `describe` 內，新 `test()` block。**不要**為了單一互動 spec 另開 file。

## TRK-1NN regression-guard 命名

明確的回歸防線 test 用 `TRK-1NN` 編號標記在 test 名稱或 fixture docstring。`TRK-100~199` 是 [`planning-id-mapping.md`](../../docs/internal/planning-id-mapping.md) 定義的「產品 / portal regression registry」分區（ADR-501 planning-SSOT 將舊 `REG-NNN` 凍結、遷移為此區段 — 例如 `REG-004` → `TRK-104`）。**`REG-NNN` 為 frozen legacy namespace**；新的回歸防線改用 `TRK-<issue 號>`（見下方 SOP），`TRK-1NN` 只剩既有的幾號；舊 commit / playbook 裡的 `REG-NNN` 仍可 grep，對應關係查 mapping 表。

| 編號 | 防的是 |
|------|--------|
| TRK-101 | （reserved — 在 source comments 內標註的第一個 cataloged regression） |
| TRK-104 | **portal-safe hrefs**：絕對根路徑 `href="/foo"` 在 portal sub-path 部署會 404；`assertNoAbsoluteRootHrefs` helper 防守此類 |

**新 regression test 的 SOP**（⛔ mapping 表已凍結在 TRK-392，不要再從上面的區段取號或回填，[ADR-501](../../docs/adr/501-one-source-for-planning-items.md)，#2106）：
1. 開一張追蹤 issue，編號用它的號碼：`TRK-<issue 號>`（例：issue #2150 → `TRK-2150`）
2. test 名稱寫 `'<behavior> (TRK-<issue 號> regression guard)'`
3. spec / fixture 內若有專用 helper，docstring 寫 `(see TRK-<issue 號>)`
4. 在這個表格新增一行說明（mapping 表不用動）

## Mocking 慣例

- tenant-api 的答覆一律經 `fixtures/tenant-api.ts`（`mockTenantApi` / `fulfillApi`），navigate 前掛；手寫的 `route.fulfill` 不經 swagger 驗證，形狀錯了測試照樣綠
- 沒 mock 的端點打到靜態 server（404），tenant-manager 會當作「沒有 tenant-api」走離線資料

```typescript
const api = await mockTenantApi(page, {
  tenants: [tenantSummary('t-1')],
  me: WRITER_ME,
  groups: [{ id: 'dba', label: 'DBA', members: ['t-1'] }],
});
await loadTenantManager(page);
expect(api.urls('tenants')[0].searchParams.get('page_size')).toBe('500');
```

## Setup

```bash
make portal-build              # 從 repo 根目錄；docs/assets/dist/ 不在 git 裡（#3738），不先 build 工具頁會 404
cd tests/e2e
npm install
npx playwright install chromium
```

## 跑

完整指令清單看父 README 的 cheat sheet。本目錄局部：

```bash
npm test                       # 全部（含 @visual）
npm run test:critical          # 只跑 @critical
npm run test:visual            # 跑 @visual（需要 Linux baseline）
npm run test:visual:update     # 更新 baseline（只能 Linux 或 dev container 跑）
npm run test:ui                # 互動模式
npm run test:headed            # 看瀏覽器
npm run test:debug             # 步進
npm run lint                   # eslint（A-13 fixme/skip guard）
```

環境變數：

```bash
BASE_URL=http://my-portal.dev npm test   # 自訂 portal URL（預設 http://localhost:8080/interactive/）
DEBUG=pw:api npm test                    # 開啟 debug log
CI=true npm test                         # CI 模式（1 retry、4 workers，見 playwright.config.ts）
```

## CI 對應

GitHub Actions：`.github/workflows/ci.yml` 的 `smoke-tests-run` job，它自己就是 required check `Smoke Tests (Chromium)`（`.github/required-checks.yaml` 的 `kind: job`：沒有 needs／if，不會被 skip）。觸發：push to main 與每支 PR 都跑（[#3756](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3756) 起不設 path filter）。spec lint（A-13）仍在 `.github/workflows/playwright.yml`。CI 跑 `npm test`，**含 `@visual`**（`visual.spec.ts` 每支 PR 都比對 baseline）；視覺基線由 `visual-baseline.yaml` 的 `workflow_dispatch` 手動更新。

## Debug

- **Element not found**：`npm run test:ui` 看 selector；`toBeVisibleWithDiagnostics()` 失敗時自動 dump 所有 testid（見 fixture contract 表）
- **Cold-start 風險**：先看 [testing-playbook.md §LL §11](../../docs/internal/testing-playbook.md) 的 cold-start contract
- **CI flake / hang**：先看 [testing-playbook.md §LL §13](../../docs/internal/testing-playbook.md)（CI E2E hang → reproduce locally first）
- **截圖**：失敗時自動存 `test-results/`；HTML report 跑 `npx playwright show-report`

## Best Practices（局部，互補）

父 README 已說明跨類別共通原則。本目錄專有的：

1. **portal 工具優先用 `loadPortalTool` + `runToolSmokeChecks`**——別再 `page.goto('../assets/jsx-loader.html?...')` 自己寫了。fixture 已經處理 `document.title` 等待 + axe gate + 404 sentinel。
2. **`data-testid` 優於 CSS class**——portal 元件已普遍 attach。
3. **`waitForPageReady` 用於 cold-start 場景**——CI 的 Python http.server 慢，networkidle 可能 timeout 到 axe 跑空白頁。

## Related

- [Testing Playbook](../../docs/internal/testing-playbook.md) — CI flake / Go race / Playwright timeout 排錯
- [test-coverage-matrix.md](../../docs/internal/test-coverage-matrix.md) — E2E 場景 × 功能域覆蓋矩陣
- [Playwright docs](https://playwright.dev/docs/intro)
