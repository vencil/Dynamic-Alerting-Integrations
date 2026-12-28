---
section: Changed
topic: docs
issues: [5234]
breaking: true
created: 2026-12-26T11:00:00+00:00
---
- **⚠️ BREAKING：遷移文件收斂，舊版平台告警的 `runbook_url` 會連不到**：`integration/troubleshooting-checklist` 移除，平台告警（`CronJobLastRunFailed`、`MassExporterOutage`、Prometheus 重新載入失敗等）的處理步驟移到 `docs/troubleshooting.md`，規則包的 `runbook_url` 已改；**已部署的舊規則包仍指向舊網址，升級規則包後才會恢復**。VictoriaMetrics 的操作改看官方文件。`scenarios/staged-adoption-guide` 移除，規則去留見「影子比對與切換」。遷移指南改為先選路線的入口頁，遷移引擎與 Toolkit 安裝頁縮短；從舊版 chart 搬到切片的步驟移到 `integration/gitops-deployment.md`。Toolkit 安裝頁修正：Windows 範例在 hash 不符時會停下，並註明 `da-tools migrate` 只在映像裡提供。
