---
section: Fixed
topic: dx
issues: [5041]
created: 2026-12-20T09:00:00+08:00
---
- **`stop_evidence` 證據 hook 不再誤擋引號內的管線、省略的重導向與條件式問句（dx；[#5041](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5041)）**：比對引用的 `$ <指令>` 與本輪實際跑過的指令時改以 shell token 比對——`&&`／`||`／`;`／`|` 只在引號外才切段（`jq '.a | .b' f` 是一條指令），重導向（`> f`、`2>&1`、`>> log`）兩邊都略過；引號內的 `'>'` 仍算參數。宣稱字只出現在條件子句裡的問句（「CI 綠了後要合併嗎？」）不再算宣稱，問句前先下結論的（「測試通過了，要合併嗎？」）照擋。
