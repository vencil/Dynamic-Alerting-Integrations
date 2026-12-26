---
section: Fixed
topic: da-guard
issues: [5245]
created: 2026-12-26T11:00:00+00:00
---
- **同一份設定重複執行，鍵判決的 `disable` 標註不再時有時無（da-guard；[#5245](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5245)）**：用退役鍵名寫的 `_critical` 或帶維度的鍵（例如 `mysql_cpu_critical`），自己有時段讀成 `disable`、又跟著 base 一起關掉時，`key-verdict` 與 `served-values --disable-effects` 的 `disable` 欄位有時是 `noop`、有時是空的，`da-tools explain-keys --assert` 因此時過時不過。現在固定保留兩個標註，與用現役鍵名寫時相同；擋不擋不變。**升級時**：`--assert` 的預期檔若剛好記到空的那種，重新產生一次。
