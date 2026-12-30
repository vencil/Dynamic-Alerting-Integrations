---
section: Added
topic: rule-packs
issues: [5089]
breaking: true
created: 2026-12-22T00:00:00+00:00
---
- **⚠️ breaking：MariaDB、PostgreSQL、Redis、MongoDB 新增 21 條告警（[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：涵蓋 Galera、開啟檔案、prepared statement、InnoDB；PostgreSQL 角色改變、standby 斷線、沒人用的 slot、鎖、長交易、交易 ID；Redis master 斷線、Cluster、RDB／AOF；MongoDB 成員、選舉、oplog。清單見 `rule-packs/ALERT-REFERENCE.md`。**升級後會新收到告警**，其中 critical 有 Galera 全部未就緒、Redis master 斷線、Cluster 異常、寫入磁碟失敗、oplog 追不上。`mysql_innodb_log_waits_rate`、`mysql_innodb_history_list_length`、`pg_long_transaction_seconds`、`pg_connected_standbys`（每個有 primary 的叢集最少連著幾個 standby，少了響 critical；Aurora reader 與靠 WAL 封存的不算）要租戶寫門檻值才會響。交易 ID 告警要 postgres_exporter 加 `--collector.database_wraparound`。內建預設值表換新（摘要 `c02693024b7e`）：threshold-exporter、tenant-api 與 platform 規則包要一起升級，否則 `BuiltinDefaultsDigestMismatch` 會響。
