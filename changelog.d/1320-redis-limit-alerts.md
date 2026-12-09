---
section: Added
topic: rule-packs
issues: [1320]
created: 2026-12-09T18:00:00+00:00
---
- **Redis 不必填值的上限告警（rule-packs；[#1320](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1320)）**：新增四條告警，都讀 Redis 自己回報的上限，不需要任何閾值。`RedisConnectionSaturation`（warning）：最滿的實例連線數超過 maxclients 的 90% 達 5 分鐘；分母先讀 INFO 的 `redis_max_clients`，CONFIG 被停用（託管服務常見）時也拿得到，沒有才退回 `redis_config_maxclients`。`RedisMemoryNearMaxmemory`（warning）：`maxmemory_policy` 為 `noeviction` 的 master，記憶體超過 maxmemory 的 90% 達 5 分鐘；有 eviction policy 的快取本來就貼著上限，maxmemory 為 0 則沒有上限，兩者都不算。`RedisRejectedConnections`、`RedisOOMRejectingWrites`（critical）：過去 5 分鐘內 Redis 在 maxclients 拒絕了連線，或在 maxmemory 以 OOM 拒絕了指令（後者需 Redis 6.2 以上；Redis 在第一次 OOM 之後才輸出這個計數器，所以計數器出現時的值就是新增的次數）。實例開始被抓取後的頭 5 分鐘內，這兩條不會響（label 組合 5 分鐘前就存在才算增量，避免把累積次數當成新的拒絕）。比例一律逐實例相除再取最大值。`redis_memory_used_bytes`、`redis_connected_clients` 不再標「待改比值」，改為「依部署而定」，仍要部署方自己給值。90% 取自 awesome-prometheus-alerts 的 Redis 規則。至此沒有任何 key 再標「待改比值」，threshold registry 的 `portability` 移除 `ratio_pending` 這個值（schema 一併拿掉），只剩 `portable` 與 `site_specific`。
