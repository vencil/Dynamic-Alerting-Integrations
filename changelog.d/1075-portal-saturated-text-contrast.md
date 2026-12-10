---
section: Fixed
topic: portal
issues: [1075]
created: 2026-12-09T23:34:16+00:00
---
- **Portal 錯誤／警告文字改用通過 WCAG AA 的顏色（portal；[#1075](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1075)）**：11 支工具裡把飽和的 `--da-color-error`／`--da-color-warning` 當文字色的 37 處（錯誤訊息、警告提示、「START HERE」徽章等），以及 Tenant Manager 的 API 錯誤／警告提示框文字，改用 `-text` 變體；淺色主題下原本只有約 2–3.8:1。`da/no-saturated-text-token` 改為也追同一檔宣告的變數（`const c = …; color: c`），該規則的 bulk suppressions 歸零，之後新增的違規一律擋下；新增測試從 `design-tokens.css` 驗證 `-text` 變體在兩種主題下對 `-soft`、surface、bg 都達 4.5:1。Tenant Manager 的「刪除群組」按鈕改用既有的 `buttonDanger` 樣式，並移除 Notification Previewer 未使用的 `badge*` 樣式。
