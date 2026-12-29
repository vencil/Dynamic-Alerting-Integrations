---
section: Added
topic: rule-packs
issues: [5357]
breaking: false
created: 2026-12-29T15:12:04+00:00
---
- **邊緣叢集失聯時中央會告警（平台規則包）**：根目錄 `_defaults.yaml` 的 `clusters:` 列出的叢集，沒有任何租戶 exporter 資料送到時響 `ExpectedClusterAbsent`（critical），直到恢復或從清單拿掉；有資料卻沒列的叢集響 `ClusterUndeclared`（warning）。沒寫 `clusters:` 時兩條都不響。做法見[多叢集整合指南](docs/integration/federation-integration.md#讓邊緣失聯時有告警)。
