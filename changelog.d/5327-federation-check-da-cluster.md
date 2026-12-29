---
section: Fixed
topic: tools
issues: [5327]
breaking: false
created: 2026-12-29T00:10:00+00:00
---
- **`federation-check central` 改用 `da_cluster` 數叢集**：邊緣只設了 `da_cluster`、沒設 `cluster` 時，原本會把所有叢集算成一個 `local` 並標成通過。中央收到的資料都沒有 `da_cluster` 時，現在是警告。
