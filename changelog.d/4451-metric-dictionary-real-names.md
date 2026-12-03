---
section: Changed
topic: da-tools
issues: [4451]
created: 2026-12-02T02:21:11+00:00
---
- **metric-dictionary 只留有 `golden_rule` 的條目；有 `exporters:` 的 pack，其字典鍵由釘住版本的真實 exporter 核對（da-tools；[#4451](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4451)）**：刪掉 10 個沒有 `golden_rule` 的參考條目（`migrate_rule` 本來就不依它們行動；其中 3 個是上游不存在的名稱，例如 `kafka_consumer_group_current_offset`），`golden_rule` 改為必填。`analyze_rule_pack_gaps` 對這些名稱改由前綴比對歸到同一個 pack（信心 0.7，原為 1.0）。字典鍵必須是其 `golden_rule` 實際讀的指標（[#4479](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4479)），所以 pack 有 `exporters:` 時，鍵已隨 pack 的讀取一起由 CI 的真實抓取核對。
