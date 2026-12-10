---
section: Added
topic: rule-packs
issues: [4660]
created: 2026-12-10T16:00:00+00:00
---
- **ClickHouse 已撞上限時告警，不必填值（rule-packs；[#4660](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4660)）**：新增兩條 critical 告警。`ClickHouseRejectedConnections`：過去 5 分鐘內，TCP、HTTP、MySQL、PostgreSQL 或 Interserver 介面（含 TLS 版）有連線在 `max_connections` 被拒絕。`ClickHouseRejectedInserts`：過去 5 分鐘內有 INSERT 因 part 過多（Too many parts）被拒絕。ClickHouse 內建的 `/metrics` 不輸出 `max_connections`，做不出佔上限的比例，所以改看被拒的次數。實例換位址或改 job 後的頭 5 分鐘不會響。
