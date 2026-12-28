---
section: Fixed
topic: tenant-api
issues: []
breaking: false
created: 2026-12-28T14:12:05+00:00
---
- **調高設定產生器的容器記憶體，判定的記憶體上限會跟著變大（tenant-api chart）**：`GeneratorJudgementMemoryNearLimit` 和 `GeneratorTreeNearSupportedSize` 會叫人把 `--memory-limit-bytes` 和 `generator.resources` 一起調高，但 chart 沒有前者的設定值，只調後者沒有效果。現在 chart 依容器記憶體算出上限：扣掉常駐程序的 128Mi 再除以二，例如 1Gi 是 448Mi。預設的 512Mi 算出來就是原本的 192Mi，不改設定的部署沒有變化。
