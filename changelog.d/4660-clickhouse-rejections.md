---
section: Added
topic: rule-packs
issues: [4660]
created: 2026-12-10T16:00:00+00:00
---
- **ClickHouse 已撞上限時告警，不必填值（rule-packs；[#4660](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4660)）**：新增兩條 critical 告警。`ClickHouseRejectedConnections`：過去 5 分鐘內，TCP、HTTP、MySQL、PostgreSQL 或 Interserver 介面有連線被拒絕（通常是撞到 `max_connections`，也可能是開不出執行緒）；各介面的 TLS 版也一併讀，但預設設定下不輸出，未實測。`ClickHouseRejectedInserts`：過去 5 分鐘內有 INSERT 因 part 過多（Too many parts）被拒絕。ClickHouse 內建的 `/metrics` 不輸出 `max_connections`，做不出佔上限的比例，所以改看被拒的次數。實例換位址或改 job 後的頭 5 分鐘不會響。ClickHouse 重啟後若在 5 分鐘內被拒數又回到重啟前的值，看不到計數歸零，這段期間的被拒會漏報。設了多個實際綁定的 `listen_host` 時，只看得到最後一個綁定的位址上的被拒數（各 listener 寫同一個指標名，後寫的蓋掉前面的）；映像預設的 `::` 與 `0.0.0.0` 只綁得上一個，不受影響。
