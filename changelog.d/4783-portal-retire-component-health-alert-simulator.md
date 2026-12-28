---
section: Removed
topic: portal
issues: [4783]
breaking: true
created: 2026-12-13T07:37:47+00:00
---
- **portal 退役 Component Health 與 Alert Simulator 兩支工具（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：Component Health 是一份寫死的舊快照、沒有文件引用；Alert Simulator 吃平台不存在的閾值鍵（`pg_cache_hit_ratio`、`redis_memory`、`kafka_lag`），其功能由 Self-Service Portal 的「告警預覽」分頁以真實 Rule Pack 資料涵蓋。舊連結 `?component=alert-simulator`（含 `../interactive/tools/alert-simulator.jsx` 路徑寫法）會導到 Self-Service Portal 並改寫網址；`?component=component-health` 明說已退役、沒有替代工具，不再是載入失敗。文件連結改指 Self-Service Portal 或 Routing Trace。
