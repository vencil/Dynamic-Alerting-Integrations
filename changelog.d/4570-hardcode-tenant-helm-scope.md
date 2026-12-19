---
section: Fixed
topic: ci
issues: [4570]
created: 2026-12-14T18:01:06+00:00
---
- **租戶名寫死檢查現在會掃 Helm chart（lint；[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：`hardcode-tenant-check` 原本列的 `helm/templates/` 在 repo 裡不存在，各 chart 的 `helm/<chart>/templates/` 從沒被掃過；改成掃整個 `helm/`，並拿掉同樣不存在的 `cmd/`、`internal/`、`pkg/`。hook 的觸發路徑與腳本的掃描根目錄改由測試對齊。不可協商 `NN-tenant-agnostic` 的範圍改指向這份掃描根目錄，並寫明 promtool 測試輸入不在此列。
