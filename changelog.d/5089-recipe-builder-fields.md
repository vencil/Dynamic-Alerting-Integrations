---
section: Fixed
topic: portal
issues: [5089]
created: 2026-12-23T10:00:00+00:00
---
- **Recipe Builder 補上 `reduce`、`instances`、`measure`、`min_base` 四個欄位（portal；[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：以前表單沒有這些欄位，只能改 YAML。編輯一筆沒寫 `instances` 的 `gauge_ratio`、改成 `change` 時，還會從「任一實例觸發」默默變成「租戶總和」；現在 `gauge_ratio` 與 `change` 之間切換會保留原本的判斷方式，與新 recipe 的預設不同時寫進宣告。切換 recipe 後再切回來，`op`、`window`、`instances` 也會還原。`min_base`、`quantile`、`window` 格式不對時會說明原因。`threshold` 的摘要改成說明實際讀的值：`reduce: last` 讀當下值，其餘是視窗內的平均、最大或最小值。
