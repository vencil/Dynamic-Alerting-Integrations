---
section: Added
topic: custom-alerts
issues: [4990]
created: 2026-12-20T23:50:27+00:00
---
- **新 recipe `gauge_ratio`：兩個 gauge 當下值的比值（custom alert；[ADR-100](docs/adr/100-gauge-ratio-recipe.md)；[#4990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4990)）**：例如 PVC 已用／容量、連線池 active／max，與分數門檻比較（大於 0、可超過 1），分母 `> 0` 守衛。`instances` 選判定方式：`per_instance_any`（預設）逐實例相除、任一越線就觸發，依 op 取 max／min；`tenant_total` 比租戶的分子總和除以分母總和。逐實例只配得上標籤相同的兩個 gauge，標籤不同的組合不會響，請用 `tenant_total` 或平台 rule pack；cAdvisor working set 對 kube-state-metrics limit 兩種模式都會算錯（limit 依 `resource` 分 cpu／memory），請用 `rule-pack-kubernetes.yaml`。其他 recipe 寫了 `instances` 現在會被拒收（先前是被忽略）。`instances` 一定進 recipe_id（`inst_<值>`）。沒有 `window`，持續看 `for`；名稱以 `_total`／`_bucket`／`_created` 結尾的 counter 會被拒收，改用 `ratio`。另修 ADR-105 §10（容量不能用 `ratio`）與治理文件 §8 的 label-form 範例（counter 改用 `rate`）。
