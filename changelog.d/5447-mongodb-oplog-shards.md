---
section: Fixed
topic: rule-packs
issues: [5447]
created: 2027-01-02T10:41:00+00:00
---
- **MongoDB sharded cluster 的 `MongoDBOplogWindowShort` 改成每個 shard 各自判斷（rule-packs；[#5447](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5447)）**：原本會拿一個 shard 的落後比例配另一個 shard 的趨勢，某個 shard 有固定延遲的成員時，另一個 shard 快追不上也不會響；反過來也會誤報。記錄規則 `tenant:mongodb_primary_lag:by_replicaset` 與 `tenant:mongodb_oplog_lag:by_replicaset` 多了 `rs_nm` 標籤。升級後這條告警要重新累積 30 分鐘（「穩定落後」那種情況要 6 小時）才會開始判斷。
