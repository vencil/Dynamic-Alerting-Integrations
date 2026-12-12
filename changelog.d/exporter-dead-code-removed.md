---
section: Removed
topic: exporter
issues: []
created: 2026-12-12T03:53:50+00:00
---
- **⚠️ breaking（Go API）：`pkg/config` 移除沒有任何 production 呼叫端的匯出函式**：`ParseHHMM`、`ClampDuration`、`FormatDuration`、`MatchTimeWindow`、`ParseKeyWithLabels`、`ParseLabelsStringWithOp`、`ScheduledValueFromRaw`、`MergePartialInto`、`DeepMerge`、`ExtractTenantRaw`、`ParseRootChainDefaults`、`EffectiveTreeLogged`（改用 `EffectiveTreeWith` 帶零值 `ScanOptions`）、`ComputeMergedHashFromChain`（改用 `…FromChainDoc`）、`CollectDefaultsChain`／`…POSIX`、`DeadEntryReasons`、`NotServedReasons`、`ValueShape`、`ScopedTenants.ProfileRoutingKeys`。exporter、da-guard、tenant-api 的行為不變。
