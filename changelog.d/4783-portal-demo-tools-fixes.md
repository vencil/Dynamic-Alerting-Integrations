---
section: Fixed
topic: portal
issues: [4783]
created: 2026-12-13T07:13:56+00:00
---
- **portal 示範工具：連結與指令都指向真的東西（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：入門總覽的 6 個工具連結改走 `jsx-loader.html?component=`（原本的 `<tool>.html` 在 da-portal 會被靜默退回 Hub），Deployment Wizard 的兩個連結不再跳出 Pages 的 base path；不存在的 `da-tools alert-create`、`guard defaults-impact --pr`、`make verify-release VERSION=` 換成真實指令。
  Threshold Calculator 產出的 YAML 只含平台認得的閾值鍵（`pg_cache_hit_ratio`、`redis_memory`、`kafka_lag` 等虛構鍵換成 `pg_replication_lag`、`redis_memory_used_bytes`、`kafka_consumer_lag` 等），百分比單位的建議值上限 100%；Runbook Viewer 的 6 份 runbook 改掛 rule pack 裡真的告警名。CI/CD Setup 與 Deployment 精靈的步驟列只能往回跳，不再能越過「至少一個 Rule Pack」等檢查。Routing Trace 的 label key 欄位改用與 Alert Builder 同一套檢查並提示。
