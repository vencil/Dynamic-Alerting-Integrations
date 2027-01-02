---
title: "tests/e2e — 瀏覽器測試"
audience: [contributors, ai-agent]
lang: zh
---

# tests/e2e — 瀏覽器測試

> 用 Playwright 在 Chromium 裡打開 portal，檢查頁面載入、主要操作、無障礙與畫面。元件的內部邏輯請寫在 `tools/portal/tests/`。

## 第一次執行

```bash
make portal-build              # 在 repo 根目錄；沒先 build，工具頁會是 404
cd tests/e2e
npm install
npx playwright install chromium
npm run test:ui                # 互動模式，最適合開發
```

portal 的靜態伺服器會自動啟動在 8080。

| 想做什麼 | 指令 |
|---|---|
| 全部 | `npm test` |
| 一個檔案、一個測試 | `npx playwright test tenant-manager.spec.ts -g "<名稱>"` |
| 看著瀏覽器跑、逐步執行 | `npm run test:headed`、`npm run test:debug` |
| 看上次的報告 | `npx playwright show-report` |
| 比照 CI | `CI=true npm test` |
| 對另一個 portal 跑 | `BASE_URL=http://my-portal.dev npm test` |

螢幕閱讀器的測試在 `screen-reader/`，要在 Windows 或 macOS 上用真的 NVDA 或 VoiceOver 跑，所以不在 `npm test` 裡，每週由 `screen-reader.yaml` 執行。真人驗收的步驟見[螢幕閱讀器驗收](../../docs/internal/screen-reader-acceptance.md)。

## 新增一支 portal 工具的測試

```typescript
import { test } from './fixtures/portal-test';
import {
  loadPortalTool,
  runToolSmokeChecks,
  assertNoAbsoluteRootHrefs,
} from './fixtures/portal-tool-smoke';

test.describe('<工具名稱> @critical', () => {
  test('loads via jsx-loader and passes smoke checks', async ({ page }) => {
    await loadPortalTool(page, '<tool-registry 的 key>');
    await runToolSmokeChecks(page, { expectedTitleMatch: /<標題關鍵字>/i });
  });

  test('uses portal-safe hrefs (TRK-104 regression guard)', async ({ page }) => {
    await loadPortalTool(page, '<tool-registry 的 key>');
    await assertNoAbsoluteRootHrefs(page);
  });
});
```

同一個工具的操作測試加在同一個 `describe` 裡，不另開檔案。

⛔ **一律從 `./fixtures/portal-test` import `test`**，不要直接用 `@playwright/test`：它會套上出貨的 CSP，違反就失敗。只要有一支測試繞過它，整輪都會失敗。自己開的 `browser.newContext()` 要另外呼叫 `guardContext()`。

## 共用的 fixture

| 檔案 | 用途 |
|---|---|
| `portal-test.ts` | 每支測試的起點，套用並檢查 CSP |
| `portal-tool-smoke.ts` | 開啟工具頁；檢查標題、載入失敗、無障礙（任何違規都失敗；非 critical 的可用 `allowedNonCriticalViolations` 放寬）；找出會在子路徑部署下壞掉的 `/` 開頭連結 |
| `tenant-api.ts` | 代答 tenant-api，並用 OpenAPI 檢查代答的內容 |
| `axe-helper.ts` | 無障礙掃描。`checkA11y()` 只回報，要不要失敗由呼叫的人決定 |
| `diagnostic-matchers.ts` | `toBeVisibleWithDiagnostics()`：找不到元素時列出頁面上所有的 test id |

參數寫在各檔案的註解裡。

## 代答 tenant-api

在開啟頁面之前先設定：

```typescript
const api = await mockTenantApi(page, {
  tenants: [tenantSummary('t-1')],
  me: WRITER_ME,
  groups: [{ id: 'dba', label: 'DBA', members: ['t-1'] }],
});
await loadTenantManager(page);
expect(api.urls('tenants')[0].searchParams.get('page_size')).toBe('500');
```

- 寫入端點用 `page.route` 加 `fulfillApi()`。不要手寫 `route.fulfill`，它不檢查格式，寫錯了測試照樣會過。
- 沒有代答的端點會得到 404，tenant-manager 會當成「沒有 tenant-api」而顯示離線資料。

## 標籤

寫在 `test.describe` 的標題裡，只有這兩個：

| 標籤 | 用途 | 只跑這類 |
|---|---|---|
| `@critical` | 載入、主要操作、回歸防線 | `npm run test:critical` |
| `@visual` | 畫面比對，一律寫在 `visual.spec.ts` | `npm run test:visual` |

`npm test` 與 CI 不篩標籤，全部都跑。畫面基準圖與執行環境有關，要更新時手動執行 `visual-baseline.yaml` workflow。

## 回歸防線的編號

針對某個已修正的問題寫測試時，開一張 issue，測試名稱寫 `'<行為> (TRK-<issue 號> regression guard)'`。舊的 `TRK-1xx`、`REG-xxx` 不再新增，對照見 [planning-id-mapping](../../docs/internal/planning-id-mapping.md)。

## 出問題時

- **找不到元素**：`npm run test:ui` 檢查 selector，優先用 `data-testid`，不要用 CSS class。
- **8080 被占用**：已在執行的服務會被當成 portal 直接使用；不是 portal 的話先停掉它。
- **CI 上才失敗或卡住**：見[測試排錯](../../docs/internal/testing-playbook.md#playwright-e2e-測試)。
