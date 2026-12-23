---
section: Changed
topic: rule-packs
issues: [5089]
created: 2026-12-23T00:00:01+00:00
---
- **⚠️ breaking：7 條寫死門檻的告警改讀租戶門檻，沒設就不響（[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：要維持原本的行為，在 `conf.d/<tenant>.yaml` 或根層 `_defaults.yaml` 的 `defaults:` 寫回舊值：`mysql_slow_queries_rate: "1"`、`mysql_aborted_connections_rate: "5"`、`pg_deadlocks: "30"`（5 分鐘內次數）、`pg_rollback_ratio: "0.05"`、`redis_hit_ratio: "0.9"`、`db2_sort_overflow_ratio: "0.05"`、`clickhouse_failed_queries_rate: "10"`。這些值沒有一個適合所有部署，原本租戶也無法調整。`da-tools baseline` 的 `slow_queries` 改為每秒，並印出要寫的 key。內建預設值表換成 a3f805117b13：threshold-exporter、tenant-api 與 platform 規則包要一起升級，否則 `BuiltinDefaultsDigestMismatch` 會響。
