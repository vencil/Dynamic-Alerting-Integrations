---
section: Changed
topic: rule-packs
issues: [5089]
created: 2026-12-23T00:00:01+00:00
---
- **⚠️ breaking：PostgreSQL、Redis 單台停機改為 warning，整個叢集停機或 PostgreSQL 沒有 primary 才是 critical（[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：`PostgreSQLDown`、`RedisDown` 降為 warning，維護期間不響；新增 critical 的 `PostgreSQLClusterDown`、`RedisClusterDown`（1 分鐘）與 `PostgreSQLNoPrimary`（2 分鐘），維護期間照常觸發。**升級前**：指名舊告警的自訂路由與 silence 改接這三條；postgres_exporter 要 v0.13.0 以上且沒關 replication collector，否則 primary 停機只剩 warning；primary 不在同一叢集（或沒有監控）的租戶，先在根層 `_defaults.yaml` 的 `state_filters:` 加 `pg_primary_elsewhere`（`default_state: "disable"`），再在租戶檔寫 `_state_pg_primary_elsewhere: "enable"`。限制：同一叢集裡有幾套獨立的 PostgreSQL 或 Redis 時，其中一套停機只是 warning。
