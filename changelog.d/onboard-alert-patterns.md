---
section: Added
topic: da-tools
issues: []
created: 2026-12-30T14:10:00+00:00
---
- **`da-tools onboard` 會說逐租戶複製的告警其實有幾種（da-tools）**：給 `--rule-files` 時，摘要列出寫明租戶的告警有幾條、歸成幾種，沒寫租戶與無法比較的另外列數。只差租戶和閾值才算同一種。`migration-plan.csv` 多一欄 `pattern`，`--json` 多 `summary.alert_patterns`。說明見 [CLI 參考](docs/cli-reference.md#onboard)。另修正嚴重度寫在規則群組的 `labels:` 時，被當成 `warning` 的問題。
