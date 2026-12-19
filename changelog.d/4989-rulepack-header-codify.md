---
section: Fixed
topic: rule-packs
issues: [4989]
created: 2026-12-19T04:20:40+00:00
---
- **rule pack、threshold registry 與 recipe 的說明改寫成現況（rule-packs、custom-alerts；[#4989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4989)）**：pack 檔頭不再自稱「預設啟用／選配」（以 registry 的 `default_on` 為準；Kafka、PostgreSQL 原本誤寫為預設啟用），涵蓋範圍只列實際有的告警；生成區塊改指向 `threshold-registry.yaml`；`da_custom_alert_parse_errors` 的 HELP 不再提到一條不存在的告警；recipe 試算對尚未支援的 recipe 回的訊息拿掉內部代號。新增 hook `rulepack-header-history`：pack、registry 與 recipe 檔頭不得再寫 PR 序號、階段代號、日期裁決等開發歷程。
