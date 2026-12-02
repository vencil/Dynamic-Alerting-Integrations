---
section: Changed
topic: da-tools
issues: [4451]
created: 2026-12-02T02:21:11+00:00
---
- **metric-dictionary 只留有 `golden_rule` 的條目；有 `exporters:` 的 pack，其字典鍵由釘住版本的真實 exporter 核對（da-tools；[#4451](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4451)）**：刪掉 10 個沒有 `golden_rule` 的參考條目（`migrate_rule` 本來就不依它們行動；其中 3 個是上游不存在的名稱，例如 `kafka_consumer_group_current_offset`），`golden_rule` 改為必填。`analyze_rule_pack_gaps` 對這些名稱改由前綴比對歸到同一個 pack（信心 0.7，原為 1.0）。pack 有 `exporters:` 時，字典裡歸在該 pack 的鍵必須出現在 CI 的真實抓取裡，或是 pack 登記的舊版名稱（`unchecked_alternatives`）。
