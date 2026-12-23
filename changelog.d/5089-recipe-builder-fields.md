---
section: Fixed
topic: portal
issues: [5089]
created: 2026-12-23T10:00:00+00:00
---
- **Recipe Builder 補上 `reduce`、`instances`、`measure`、`min_base` 四個欄位（portal；[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：這些欄位不必再改 YAML。`gauge_ratio` 與 `change` 之間切換會保留原本的判斷方式（任一實例觸發或租戶總和），與新 recipe 的預設不同時寫進宣告。切換 recipe 後再切回來，`op`、`window`、`instances` 也會還原。`min_base`、`quantile`、`window` 格式不對時會說明原因。`threshold` 的摘要改成說明實際讀的值：`reduce: last` 讀當下值，其餘是視窗內的平均、最大或最小值。
