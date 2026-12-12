---
section: Fixed
topic: da-tools
issues: []
created: 2026-12-12T11:11:41+00:00
---
- **`cardinality-forecast` 改數 exporter 真的產出的 `user_threshold`（da-tools）**：先前查 `count by (tenant)({__name__=~"tenant_threshold_.*"})`，平台裡沒有任何東西產出這個名字，對真的 Prometheus 永遠是「沒有基數資料」、結束碼 2。現在數 `user_threshold`，並收斂 exporter 各 replica 的重複列（chart 預設 2 個 replica 都被 scrape，不收斂會算成兩倍）——exporter 的 `max_metrics_per_tenant` 截斷的正是這些列。`generated_at` 改為帶時區的 UTC ISO 8601（例如 `2026-12-12T10:00:00+00:00`，先前是不帶時區的本機時間），`predicted_date` 也改以 UTC 日期計。
