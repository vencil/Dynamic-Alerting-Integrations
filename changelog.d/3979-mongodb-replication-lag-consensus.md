---
section: Changed
topic: rule-packs
issues: [3979]
created: 2026-12-06T14:00:00+08:00
---
- **`mongodb_replication_lag`（10 秒）登記了共識依據，不再被擋（rule-packs；[#3979](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3979)）**：原本的 blocker 理由是「來源的值不一致（10 秒與 30 秒）」，但共識依據本來就只要求出貨值落在各來源值之間。現在登記三個來源：Zabbix MongoDB 模板的警告門檻 10 秒、awesome-prometheus-alerts 對同一個 `mongodb_mongod_replset_member_replication_lag` 的 30 秒、MongoDB Atlas 建議的低優先級門檻 240 秒。這個 key 仍是 `arming: operator`，現在是「可攜，待驗證」的候選；要出貨還差綁定的 promtool 測試。`redis_replication_lag` 與 `kafka_under_replicated_partitions` 仍被擋，理由改寫成這次查到的來源與它們為何不夠。
