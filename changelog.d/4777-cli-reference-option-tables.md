---
section: Changed
topic: docs
issues: [4777]
created: 2026-12-28T00:00:00+08:00
---
- **CLI 參考頁的選項表改由程式從各命令的 `--help` 產生（[#4777](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4777)）**：參數、選項與預設值不再手寫第二份，說明文字改在工具的 `--help` 裡維護，中英各一份；`--help` 寫的預設值與程式實際的預設值不同時，檢查會擋下。第一批是日常維運的六個命令：`check-alert`、`diagnose`、`batch-diagnose`、`alert-quality`、`alert-correlate`、`cardinality-forecast`。它們的 `--help` 現在完整支援中文與英文，頁面只留用途、判斷規則、範例與結束碼，並更正 `cardinality-forecast` 的 `warning` 條件與 `alert-correlate --window` 的範例。`--prometheus` 的說明收進共用函式一份。命令的網址錨點不變。
