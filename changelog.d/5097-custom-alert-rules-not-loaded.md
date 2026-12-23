---
section: Added
topic: rule-packs
issues: [5097]
created: 2026-12-23T16:20:00+00:00
---
- **租戶宣告了自訂告警、規則卻沒有載入 Prometheus 時會告警（rule-packs；[#5097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5097)）**：平台 pack 新增 `CustomAlertRulesNotLoaded`，持續 15 分鐘觸發，指出缺哪個 `recipe_id` 的哪個嚴重度。以前閾值照送、規則不存在，告警永遠不響，也沒有任何訊號。
  ⚠️ **升級後要用同版的 da-tools 重新編譯自訂告警規則包並載入**（`da-tools compile-custom-alerts`）：告警讀 `custom_recipe_info` 新增的 `severity` 標籤，舊規則包沒有它，會一直響到重編為止。規則拆到各叢集的部署要再跑一次 `rule-pack-split` 並更新中央的規則。
  `custom_recipe_info` 改為每個形狀的每個嚴重度各一條；自己寫的查詢以 `on(recipe_id)` 接它時，先用 `max by(recipe_id, recipe, status)` 收斂。`da-tools rule-pack-split` 把它放在中央。
