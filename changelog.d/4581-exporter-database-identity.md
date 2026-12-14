---
section: Changed
topic: rule-packs
issues: [4581]
created: 2026-12-14T15:35:05+00:00
---
- **Oracle 與 DB2 的 tablespace 指標帶上資料庫身分（rule-packs；[#4581](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4581)）**：`rule-packs/exporters/oracle.yaml` 的 `oracledb_tablespace_used_percent` 多了 `db_name`（`v$database.name`，即資料庫的 DB_NAME、在 PDB 裡是 CDB 的；連到 PDB 時接上 `/` 與 `CON_NAME`，例如 `FREE/FREEPDB1`）與 `dbid`（`v$database.dbid`，在 PDB 裡是 CDB 的）；`db2.yaml` 的 `db2_tablespace_used_percent` 多了 `db_name`（`CURRENT SERVER`）。值由資料庫自己回報，同一個 RAC／pureScale 資料庫的每台 instance 送出相同的值。不需要新授權；換上新的查詢檔、重啟 exporter 即可。既有的 recording rule 與告警結果不變。
