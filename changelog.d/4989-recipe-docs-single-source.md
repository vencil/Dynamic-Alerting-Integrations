---
section: Changed
topic: custom-alerts
issues: [4989]
created: 2026-12-20T02:39:33+00:00
---
- **recipe 文件的參數說明只寫在 recipe 契約，手抄的 PromQL 形狀移除（custom alerts；[#4989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4989)）**：`rule-packs/recipes/*.yaml` 的整段 `params:`（必填、列舉、預設值與 `desc`）改由 `recipe_contract.json` 產生，說明寫在欄位的 `desc` 或 recipe 的 `param_desc`，`gen_recipe_contract.py --check` 擋漂移。沒有任何檢查的 `emitted_shape` 刪除，改指向 `da-tools compile-custom-alerts` 看實際編出的規則；其中沒寫在別處的注意事項（`ratio` 分母為 0 不觸發、`slo_burn_rate` 的 cap、覆寫代價與低流量邊界）移到 recipe 庫 README。recipe 預覽的 window 文法改讀契約產生的 `RECIPE_WINDOW_PATTERN`，不再手抄。
