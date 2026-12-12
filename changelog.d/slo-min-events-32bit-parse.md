---
section: Fixed
topic: exporter
issues: []
created: 2026-12-12T11:33:08+00:00
---
- **`slo_burn_rate` 的 `min_events` 改以 32 位元解析（exporter）**：轉成 `int` 時在任何平台都不會溢位，CodeQL 的 `go/incorrect-integer-conversion` 警告因此消失。超過上限的值，即使大到超出 int64，現在一律回「exceeds the maximum」；以前超出 int64 的值回的是「not a parseable integer」。合法值的解析與 recipe_id slug 不變。
