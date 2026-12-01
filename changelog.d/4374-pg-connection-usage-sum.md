---
section: Fixed
topic: rule-packs
issues: [4374]
created: 2026-11-29T01:00:00+00:00
---
- **PostgreSQL 連線使用率只讀到最大的一條序列，不是總連線數（rule-packs；[#4374](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4374)）**：`tenant:pg_connection_usage:ratio` 原本取 `pg_stat_activity_count` 的最大值，而這個指標是每個資料庫、狀態、使用者、應用程式各一條序列；連線分散時讀數偏低，`PostgreSQLHighConnections`／`…Critical`（`pg_connections` 是平台預設啟用的 key）會晚響或不響。postgres_exporter v0.21.1 實測 5 條連線讀成 3。現在每台伺服器加總後除以那一台自己的 `max_connections`，再取租戶叢集裡最高的一台：primary 與 replica 各自比自己的上限；v0.12.1 以前的 exporter 一支接多個 DSN 時以 `server` label 區分各台，也照台分開算。只算 client backend（idle 連線也佔 slot，照算）：exporter 的這個指標也會算進 parallel worker 與 database walsender，它們各有自己的上限（`max_worker_processes`、`max_wal_senders`），不佔 `max_connections`，現在排除。⚠️ 升級後連線分散在多個資料庫或狀態的租戶，讀數會上升，可能開始收到這兩條告警。
