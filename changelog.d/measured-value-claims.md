---
section: Changed
topic: docs
issues: []
created: 2026-12-25T09:30:00+00:00
---
- **效能與價值說明改用可重跑的量測**：README、入門與基準測試文件不再寫「規則評估不隨租戶數變慢」「變更秒級生效」等說法。規則數確實不隨租戶數增加，但評估時間會。新增 `make bench-rule-scale`：用有監控資料的租戶實測評估時間與記憶體，並比較「共用一套規則」與「每個租戶複製一套」。文件表格由量測結果檔產生，不手寫。`make benchmark` 的 `--under-load` 不再輸出 `eval_time_ms`，因為它注入的租戶沒有監控資料。
