---
section: Changed
topic: docs
issues: [4777]
created: 2026-12-28T06:00:00+00:00
breaking: false
---
- **`offboard`、`deprecate`、`migrate-builtin-defaults`、`test-notification`、`byo-check`、`federation-check`、`fed-key` 的參考頁重寫**：`byo-check` 逐項說明沒通過代表什麼；`test-notification` 寫明憑證放在 Secret 的收件者測不到，要改從 Alertmanager 送測試告警。這些命令的 `--help` 改成中英雙語短句。
