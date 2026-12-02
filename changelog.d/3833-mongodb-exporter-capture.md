---
section: Changed
topic: rule-packs
issues: [3833, 4354]
created: 2026-12-02T15:26:19+00:00
---
- **⚠️ breaking：MongoDB pack 改由釘住的 percona/mongodb_exporter 0.54.0 核對，須帶三個旗標（rule-packs；[#3833](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3833)、[#4354](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4354)）**：exporter 須帶 `--compatible-mode --collector.diagnosticdata --collector.replicasetstatus`（不帶 collector 旗標時幾乎只輸出 `mongodb_up`）。實測修好兩個讀不到的名稱：操作速率改讀 `mongodb_op_counters_total`（原本讀的 `mongodb_opcounters_total` percona/mongodb_exporter 不輸出，`MongoDBHighOperations` 在它之下從不觸發），`MongoDBNoPrimary` 改讀 `mongodb_rs_members_state`（原本的 `mongodb_mongod_replset_member_state` 在同時輸出 pack 其他名稱的版本裡都沒有，這條告警在那些版本下從不觸發）。metric-dictionary 的 `mongodb_connections_current` 改為上游名稱 `mongodb_connections`。
