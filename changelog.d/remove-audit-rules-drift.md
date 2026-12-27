---
section: Removed
topic: dx
issues: []
breaking: false
created: 2026-12-25T18:00:00+00:00
---
- **移除 `make audit-rules` 與 `scripts/ops/audit_rules_drift.py`（dx）**：自 2026-05 首次產出後沒有再留下報告。hook 計數由 `make version-check` 對帳，其餘輸出只是「內文沒提到 lint」的提示。仍需要人做的定期檢查留在 `docs/internal/quarterly-audit-sop.md`。
