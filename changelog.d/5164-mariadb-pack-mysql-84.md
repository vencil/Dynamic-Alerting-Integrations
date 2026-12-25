---
section: Fixed
topic: rule-packs
issues: [5164]
created: 2026-12-25T10:31:03+00:00
---
- **MariaDB pack 的複寫告警在 MySQL／Percona 8.4 上會響了，半同步告警也支援 `semisync_source` 外掛（rule-packs；[#5164](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5164)）**：8.4 把複寫狀態改名（`slave_*`→`replica_*`、`master_*`→`source_*`），mysqld_exporter 的指標名跟著變，`MariaDBReplicaIOThreadDown`、`MariaDBReplicaSQLThreadDown`、`MariaDBReplicationLag`（含 Critical）因此沒有資料、永遠不響，`MariaDBNoPrimary` 也認不出只有 replica 的叢集。半同步兩則告警在用 `semisync_source` 外掛的實例（8.0、8.4）上也是如此。規則現在新舊名稱都讀，門檻與語意不變；這些租戶升級後，原本就該響的告警會開始響。CI 另外以 Percona Server 8.4 核對整個 pack。
