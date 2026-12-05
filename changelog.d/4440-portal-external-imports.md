---
section: Fixed
topic: portal
issues: [4440]
created: 2026-12-05T11:51:16+00:00
---
- **portal「網路請求只經 `apiFetch`」檢查補上兩種看不到的請求（[#4440](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4440)）**：URL import（`import x from 'https://...'`、`import('https://...')`）會被 esbuild 標成 external、原樣留在產物裡由瀏覽器載入，卻不在 metafile inputs 裡；`tools/portal/build.mjs` 新增 `--externals`，列出 metafile 裡 `external: true` 的 import，`tools/portal/tests/network-calls-only-in-api-fetch.test.ts` 斷言它為空。參數不是字串字面值的動態 `import()`（如 `import(window.u)`）會載入任意 URL，現在也判紅。
