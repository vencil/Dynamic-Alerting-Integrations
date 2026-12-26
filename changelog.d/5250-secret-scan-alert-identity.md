---
section: Fixed
topic: ci
issues: [5250]
created: 2026-12-26T11:44:09+00:00
---
- **main 歷史裡已判為誤判的 secret scan 發現，不再因檔案改動重開告警（ci；[#5250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5250)）**：
  夜間掃描的發現固定在舊 commit，但告警的身分原本取自目前檔案同一行的內容，那一行一改就開出新告警。現在身分改由
  detector、commit、檔案與行號算出，不含疑似金鑰的值。發現在 commit 訊息裡時，告警會寫出是哪個 commit。
  升級後第一次夜間掃描會把現有告警換號一次。哪些情況會擋 PR 不變：verified 照樣轉紅。
