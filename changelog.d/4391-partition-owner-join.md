---
section: Added
topic: rule-packs
issues: [4391, 4581]
created: 2026-12-03T01:11:25+00:00
---
- **共用資料庫的 tablespace 可以交給其他租戶（rule-packs、exporter；[#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391)、[#4581](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4581)）**：資料庫擁有者在自己的 conf.d 寫 `_partition_owners`（`db_name`、`tablespace`、精確值、目標租戶），Oracle 與 DB2 的 tablespace 規則以 `on(tenant, db_name, tablespace)` join threshold-exporter 送出的 `da_partition_owner`，把該資料庫每台 instance 的序列移給目標租戶；沒宣告或沒帶 `db_name` 的留給擁有者。`db_name` 由平台的 exporter 查詢從資料庫讀出（Oracle `v$database.name`，PDB 再接 `/` 與 PDB 名；DB2 `CURRENT SERVER`）。只能寫在租戶檔或根平台檔的 `tenants:`，每個擁有者最多 500 筆。四條告警都發給擁有者：`PartitionOwnerConflict`、`PartitionOwnerDatabaseUnseen`（exporter 的資料庫沒回應或 exporter 告警已指名它停了時，只對它送過的資料庫不響）、`PartitionOwnerUnmatched`、`PartitionOwnerDatabaseAmbiguous`（僅 Oracle，同名不同 `dbid`）。⚠️ 先部署新的 exporter 查詢設定再寫宣告；該寫的值用 `count by(tenant, db_name) (oracledb_tablespace_used_percent or db2_tablespace_used_percent)` 查。見 [ADR-040](docs/adr/040-partition-owner-join.md)。
