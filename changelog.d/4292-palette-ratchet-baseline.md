---
section: Changed
topic: portal
issues: [4292]
created: 2026-11-29T02:31:00+00:00
---
- **⚠️ breaking：Tailwind 色票改為每檔計數 baseline，`gray-*`／`white`／`black` 也擋（`design-token-usage`；[#4292](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4292)）**：色票名單收成單一常數 `scripts/tools/_lib_palette.py`（Tailwind v3 全部 22 個預設色系加 `white`／`black`），lint 與 `scan_component_health.py` 共用同一個計數函式。lint 每次全量掃描 `tools/portal/src/` 的 `.jsx` 與 `.js`，比對 `tools/portal/palette-baseline.json`：計數增加、下降但 baseline 沒更新、baseline 列的檔案已不存在、新檔有色票，四種都擋；遷掉色票後跑 `check_design_token_usage.py --update-baseline` 並 commit。豁免改為同一行註解 `palette-ok: <理由>`，`slate-900`／`slate-100` 依色階的豁免與 `/* token-exempt */` 對色票的效力都取消。hex／px／飽和 token 當文字色三條規則照舊只看 diff 新增行，但也開始掃 `.js`。另補 `--da-color-success-text`、`--da-color-info-text`（深淺兩主題）。ADR-013 決策 2 與標題改寫，並寫入 `tailwind.config.theme.colors` 只留 token 的終態與觸發條件。
