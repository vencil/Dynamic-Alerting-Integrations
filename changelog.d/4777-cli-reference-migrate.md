---
section: Changed
topic: docs
issues: [4777]
created: 2026-12-28T04:30:00+00:00
breaking: false
---
- **搬移與 Prometheus Operator 相關的八個命令，參考頁改成以查表為主**：`rule-pack-diff`、`silencer-drift-check`、`operator-generate`、`operator-check`、`runtime-audit`、`migrate-to-operator`、`migrate-credentials`、`rule-pack-split`。每個命令說明結果代表什麼、要怎麼處理；退回 ConfigMap 模式的步驟只留在 Prometheus Operator 整合頁。這些命令的 `--help` 改成中英雙語短句。
