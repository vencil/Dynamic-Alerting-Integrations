---
section: Fixed
topic: rule-packs
issues: [4033]
created: 2026-11-25T15:30:00+00:00
---
- **`PostgreSQLHighDeadlocks` 改看過去 5 分鐘的死鎖次數，短時間爆發不再漏掉（rule-packs；[#4033](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4033)）**：原本的條件是每秒速率 `tenant:pg_deadlocks:rate5m > 0.1` 加 `for: 5m`。短時間的爆發（例如 30 秒內 60 次）滑出 5 分鐘窗口後速率歸零，條件最多成立約 4 分 45 秒，等不到 `for: 5m`，告警不會觸發。現在改為 `tenant:pg_deadlocks:increase5m` 比次數、`for: 1m`（與 `DB2HighDeadlockRate` 同一做法）。門檻改由租戶 key `pg_deadlocks` 給（見 #5089 的條目），舊的 0.1 次／秒換算成每 5 分鐘 30 次。比較的是 Prometheus 外推後的 `increase()`：爆發的原始次數比 30 少幾次就可能觸發（抓取間隔愈長差愈多），VictoriaMetrics 不外推、比原始次數。⚠️ 計數器跳到另一個非零值（failover、exporter 改指向另一個節點）會被算成死鎖，可能觸發一次、不到 5 分鐘；舊規則因為同一個缺陷剛好不會。告警說明改為「過去 5 分鐘 N 次死鎖」。⚠️ recording rule `tenant:pg_deadlocks:rate5m` 已移除，由 `tenant:pg_deadlocks:increase5m`（次數，不是每秒值）取代；自己的儀表板或規則若讀舊名稱，請改讀新名稱，或直接寫 `sum by(tenant, da_cluster) (rate(pg_stat_database_deadlocks[5m]))`。
