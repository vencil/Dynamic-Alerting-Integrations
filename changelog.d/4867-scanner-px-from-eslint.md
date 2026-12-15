---
section: Changed
topic: portal
issues: [4867]
created: 2026-12-15T16:36:46+00:00
---
- **元件健康掃描器的 px 計數改讀 ESLint 規則（dx；[#4867](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4867)）**：`scan_component_health.py` 的 `px_hardcoded` 原本自己比對檔案文字裡的 `<數字>px`，會把規則刻意放過的 `1px solid` 邊框算進去，又漏掉 `fontSize: 12`、`px(12)`，與 `da/no-hardcoded-px` 對不起來。現在和 hex、色票一樣，直接讀 `tools/portal/eslint-suppressions.json` 裡該規則的計數，掃描器不再自帶 px 的正規式。
