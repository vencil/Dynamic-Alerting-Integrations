---
section: Changed
topic: rule-packs
issues: [5089]
breaking: true
created: 2026-12-23T00:00:01+00:00
---
- **⚠️ breaking：PostgreSQL、Redis 單台停機改為 warning，整個叢集停機或 PostgreSQL 沒有 primary 才是 critical（[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：`PostgreSQLDown`、`RedisDown` 降為 warning，維護期間不響；新增 critical 的 `PostgreSQLClusterDown`、`RedisClusterDown`（1 分鐘）與 `PostgreSQLNoPrimary`（2 分鐘），維護期間照常觸發。**升級前**：critical 專用的自訂路由要加上這三條新告警；`PostgreSQLDown`、`RedisDown` 的匹配保留給 warning，原本限定 `severity="critical"` 的要另設 warning 路由。針對單台的 silence 只會蓋住 warning，新的 critical 以整個叢集為單位、沒有 `instance`，silence 它等於整個叢集停機也不通知；postgres_exporter 要 v0.13.0 以上且沒關 replication collector，否則 primary 停機只剩 warning；primary 不在同一叢集（或沒有監控）的租戶，先在根層 `_defaults.yaml` 的 `state_filters:` 加 `pg_primary_elsewhere`（`default_state: "disable"`），再在租戶檔寫 `_state_pg_primary_elsewhere: "enable"`；這個開關對整個租戶生效，開啟後它的每個叢集都不再檢查 primary，仍需要檢查的叢集請另外監控。限制：一支 exporter 監控多台 PostgreSQL 時只提供第一台的角色，第一台若是 standby 會誤報沒有 primary；同一叢集裡有幾套獨立的 PostgreSQL 或 Redis 時，其中一套停機只是 warning。
