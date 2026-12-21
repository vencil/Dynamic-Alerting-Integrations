---
section: Changed
topic: ci
issues: [5010]
created: 2026-12-19T17:00:00+00:00
---
- **Renovate 開始升 `components/**` 的 Go 模組（[#5010](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5010)）**：`renovate.json` 加入 `gomod` manager，但預設關閉，只對 threshold-exporter、tenant-api 兩個 `go.mod` 的直接 require 打開，合成一支 `Go modules` PR，每月由落在 1–14 號的 Renovate run 開（排程不綁星期：排程 run 常晚好幾小時才起跑，曾從週一滑到週二），套件發布滿 3 天才提，排在映像 PR 之後；major 要在 Dependency Dashboard 打勾。`go` 指令、indirect require、da-read 的所有依賴（Prometheus／Alertmanager 仍跟映像同一支 PR 升，其餘跟著它們）、以本地 `replace` 滿足的模組，以及 `scripts/**`、`tests/**` 的 Go 模組都不歸它。exporter 的 `prometheus/prometheus` 用與 da-read 相同的 versioning，不會把舊的 `v2.*+incompatible` 當成新版。升 `prometheus/common` 或 `metricsql` 時 PR 會先紅，PR 內文寫明要手改的檔案。
