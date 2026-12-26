---
section: Fixed
topic: docs
issues: []
created: 2026-12-26T06:00:00+00:00
---
- **四條平台告警的 `runbook_url` 指到有處置步驟的頁面（rule-packs、helm）**：`FederationRevocationReconcileStale`、`FederationGatewayRevocationLoadFailure`、`TenantProjectionFanoutDiscardSpike`、`TenantLogQueryRejectionRateAnomaly` 原本指向 ADR 或租戶指南，改指向各自的 runbook。`vector` chart 0.17.4 的說明與錯誤訊息一致寫明不接受 `when_full: block`，也不再推薦 Vector 不支援的 `drop_oldest`；`chargeback-aggregator` chart 0.4.7 的 README 更正查詢字串裡的標籤名是 `tenant`。
