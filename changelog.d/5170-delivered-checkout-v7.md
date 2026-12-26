---
section: Changed
topic: da-tools
issues: [5170]
created: 2026-12-26T12:00:00+08:00
---
- **`da-tools init` 產生的 GitHub workflow 改用 `actions/checkout@v7`（da-tools、portal；[#5170](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5170)）**：由 `@v6` 升上來，與平台自己的 workflow 同一個大版號。v7 只多擋一件事：在 `pull_request_target`／`workflow_run` 觸發的 workflow 裡取出 fork PR 的程式會失敗；產生的 workflow 不用這兩種觸發，行為不變。⚠️ 已產生的專案不會自動更新，要跟進請自行修改 workflow 裡的 `uses:` 那一行。
