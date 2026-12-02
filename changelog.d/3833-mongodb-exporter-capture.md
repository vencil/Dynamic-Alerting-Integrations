---
section: Changed
topic: rule-packs
issues: [3833, 4354]
created: 2026-12-02T15:26:19+00:00
---
- **⚠️ breaking：MongoDB pack 改由釘住的 percona/mongodb_exporter 0.54.0 核對，須帶三個旗標（rule-packs；[#3833](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3833)、[#4354](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4354)）**：exporter 須帶 `--compatible-mode --collector.diagnosticdata --collector.replicasetstatus`（不帶 collector 旗標時幾乎只輸出 `mongodb_up`）。實測修好兩個讀不到的名稱：操作速率改讀 `mongodb_op_counters_total`（原本讀的 `mongodb_opcounters_total` percona/mongodb_exporter 不輸出，`MongoDBHighOperations` 在它之下從不觸發），`MongoDBNoPrimary` 改讀 `mongodb_rs_members_state`（原本的 `mongodb_mongod_replset_member_state` 在同時輸出 pack 其他名稱的版本裡都沒有，這條告警在那些版本下從不觸發），並改為逐 replica set（`rs_nm`）計數、告警多帶 `rs_nm` label：同一租戶其他 set 有 PRIMARY 時，不再蓋掉沒有 PRIMARY 的那一個。metric-dictionary 拿掉 `mongodb_connections_current`：釘住的 percona/mongodb_exporter 不輸出這個名稱，而真名 `mongodb_connections` 有多個 `state`，字典只比對名稱，留著會把讀 `state="available"` 的舊告警也當成 `MongoDBHighConnections` 涵蓋；`da-tools migrate` 對這類舊告警改為原樣遷移。
