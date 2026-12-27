---
section: Changed
topic: rule-packs
issues: [5097]
breaking: true
created: 2026-12-23T17:00:00+00:00
---
- **`make configmap-assemble` 連同設定一起產出自訂告警的規則，參考部署的 Prometheus 已掛載（rule-packs；[#5097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5097)）**：同一次讀 conf.d 寫出 `custom-alert-rules.yaml`（ConfigMap `prometheus-rules-custom-alerts`），與切片一起套用。直接呼叫時帶 `da-guard confd-split --custom-alert-rules configmap`，預設不產出。
  ⚠️ **breaking**：本 repo 不再附 `rule-packs/rule-pack-custom-alerts.yaml` 與它的 ConfigMap（內容是開發範例租戶的告警，移到 `rule-packs/recipes/examples/`）。套用過舊的示範規則時，先 `kubectl delete configmap -n monitoring prometheus-rules-custom-alerts`（Prometheus Operator 則是 `kubectl delete prometheusrule -n monitoring da-rule-pack-custom-alerts`），再套用自己的規則。
  ⚠️ `make configmap-assemble` 現在會拒收 `/metrics` 收集不了的樹，以及規則超過 1 MiB（約 340 個形狀）的樹；`CUSTOM_ALERT_RULES=none` 只產出切片，行為同以前。
  自訂告警的指標名稱不能是 PromQL 關鍵字（`on`、`bool`、`inf` 等）：以前會編出讓 Prometheus 拒收整份規則檔的規則，現在該條目被拒收並點名。
  ⚠️ `da-guard compile-custom-alerts` 的 JSON 以 `rules_yaml`（可直接載入的規則檔）取代 `declarations`；da-tools 與 da-guard 要用同一版。
