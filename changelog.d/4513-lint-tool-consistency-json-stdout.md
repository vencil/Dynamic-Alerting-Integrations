---
section: Fixed
topic: tools
issues: [4513, 4206]
created: 2026-12-04T14:00:00+00:00
---
- **`lint_tool_consistency --json` 的 stdout 只剩文件（tools；[#4513](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4513)）**：原本 `Loaded N tools from registry` 與空行一律印在文件前，`--fix-hint` 遇到錯誤時的修正提示也寫進 stdout，結束碼 `0`／`1` 卻交出解析不了的 JSON。現在 `--json` 不印前者，修正提示改寫 stderr；非 `--json` 輸出不變。`--json` stdout 契約（stdout 恰為工具交回的一份文件）的執行期閘門擴及 `scripts/tools/lint/` 全部宣告 JSON 旗標的工具（[#4206](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4206) §4）：每支對整棵樹跑一次，乾淨樹上的這類缺陷此後會被機械擋下（只在違規分支才印的散文仍不在量測內）。
