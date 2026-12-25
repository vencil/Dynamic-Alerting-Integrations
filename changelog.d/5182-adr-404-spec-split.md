---
section: Changed
topic: docs
issues: [5182]
created: 2026-12-25T15:30:00+00:00
---
- **租戶拉回指標的 ADR 只留決定與理由，規格搬到〈租戶指標聯邦規格〉（docs；[#5182](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5182)）**：收錄檢查的判定表、token 與金鑰、儲存後端與 gateway 的上限、稽核欄位與 `status` 分桶，改寫在 `docs/design/tenant-metrics-federation.md`，節名與 [ADR-404](docs/adr/404-tenants-pull-their-own-metrics-back.md) 相同；`PrometheusRuleEvaluationFailing`、`FederationGatewayBackendErrors`、`FederationAuditPipelineSilent` 的 `runbook_url` 改指該頁。同時更正租戶上手指南的回應碼：token 過期回 401、`aud` 不符回 403。沒有改任何行為。
