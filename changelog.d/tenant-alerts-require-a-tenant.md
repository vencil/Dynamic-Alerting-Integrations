---
section: Fixed
topic: rule-packs
issues: []
breaking: true
created: 2027-01-02T02:51:00+00:00
---
- **保留原本的抓取設定時，資料庫告警不再多響一條沒有租戶的**：同一個 exporter 若同時被 `tenant-exporters` 與你原本的 job 抓，`MariaDBDown`、`RedisDown`、`PostgreSQLXIDWraparound` 等告警會對沒有 `tenant` 標籤的那一份再響一次，而且沒有任何租戶路由接得到。現在這些告警只讀有 `tenant` 的序列。
  - 影響 Elasticsearch、JVM、Kafka、MariaDB、MongoDB、Oracle、PostgreSQL、RabbitMQ、Redis 規則包。
  - **要改什麼**：抓取設定已經寫上 `tenant` 的不用改。還沒寫的，這些告警從此不響（以前會響，但租戶收不到）；請照[接上 Prometheus](docs/integration/byo-prometheus-integration.md)設定，用 `da-tools byo-check prometheus` 確認。
