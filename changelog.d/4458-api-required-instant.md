---
section: Changed
topic: exporter
issues: [4458]
created: 2026-12-05T13:31:34+00:00
---
- **⚠️ breaking（Go API）：`pkg/config` 的載入不再自己讀時鐘，時點一律由呼叫端給（exporter、da-guard、tenant-api；[#4458](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4458)）**：刪除 `LoadDir`、`LoadDirReport`、`LoadDirReportWritten`、`LoadDirFromScan`，改用 `LoadDirAt`、新增的 `LoadDirReportAt`、`LoadDirReportWrittenAt`、`LoadDirFromScanAt`；`KeyRefs`、`MergeTenantWithRootDefaults`、`MergeTenantOverRootPlatform`、`MergeParsedTenantWithRootDefaults` 多一個 `at` 參數。時點給零值（含 `FlatBuildInput.At`、`MergeFlatAt`、`SingleFileAt`）直接 panic，不再當成 `time.Now()`；帶 prior 或 observer 的 `ScanDirTree` 要改用 `ScanDirTreeWith` 並在 `ScanOptions.Now` 給時鐘。`pkg/config`（含測試）由 forbidigo 禁止 `time.Now`／`Since`／`Until`。`da-guard compile-custom-alerts` 原本載入與 `/metrics` 可否收集的判定各讀一次時鐘，現在同一次執行只用一個時點；`key-refs`、`severity-dedup` 也在入口取一次。指令輸出與 exporter 行為不變。
