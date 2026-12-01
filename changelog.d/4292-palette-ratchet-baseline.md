---
section: Changed
topic: portal
issues: [4292]
created: 2026-11-29T02:31:00+00:00
---
- **⚠️ breaking：Tailwind 色票改為每檔計數 baseline，`gray-*`／`white`／`black` 也擋（`design-token-usage`；[#4292](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4292)）**：名單收成單一常數 `scripts/tools/_lib_palette.py`（22 個預設色系加 `white`／`black`），lint 與 `scan_component_health.py` 共用計數函式；註解由 portal 的 TypeScript parser 判斷，需要 node 與 `make portal-deps`，缺了結束碼 2。lint 全量計數 build 會打包的 `tools/portal/{src,entries}` 下 `.jsx`／`.js`／`.ts`／`.tsx`（非 UTF-8 結束碼 2），比對 `tools/portal/palette-baseline.json`：計數增加、下降未更新、條目的檔已不存在、新檔有色票都擋；diff 模式下每檔另以同一計數器重數 diff base 上的內容（改名對到舊路徑），head 較多就擋。遷掉後跑 `--update-baseline` 並 commit。豁免改為同一行註解 `palette-ok: <理由>`，取消 `slate-900`／`slate-100` 與 `token-exempt` 對色票的豁免，PR body 的 bypass 也不適用。另補 `--da-color-success-text`、`--da-color-info-text`。ADR-013 決策 2 與標題改寫，並寫入終態。
