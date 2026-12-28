---
section: Fixed
topic: tenant-api
issues: []
breaking: false
created: 2026-12-28T14:05:54+00:00
---
- **修改群組、檢視或聯邦設定時，不知道有沒有存好就不再叫人直接重送（tenant-api）**：Kubernetes API 收到更新但回應遺失時，變更可能已經存好，以前卻回 `UPSTREAM_ERROR` 和 `Retry-After`，照著重送會蓋掉別人在這中間的修改。現在回 503 `WRITE_OUTCOME_UNKNOWN`、不帶 `Retry-After`，Portal 會提示先重新整理確認。確定沒有寫入的情況（連不上、沒有權限）仍然回 `UPSTREAM_ERROR`。
