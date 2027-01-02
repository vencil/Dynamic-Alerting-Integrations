---
section: Added
topic: rule-packs
issues: [5447]
created: 2027-01-02T10:40:00+00:00
---
- **MongoDB sharded cluster 整個 shard 或 config server 停機時，發出 critical（rule-packs；[#5447](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5447)）**：這時資料已經讀寫不了，原本卻只有每台一條 warning。新增 `MongoDBReplicaSetDown`（持續 1 分鐘，維護期間照樣通知）；租戶只有一組 replica set 時，仍由 `MongoDBClusterDown` 負責，不會重複。同時停兩個以上的 mongos 也會響，因為停掉的 exporter 分不出接的是哪一種。有 exporter 的帳號缺 `clusterMonitor` 時可能不響。sharded cluster 要接哪些節點見 `rule-packs/README.md`。
