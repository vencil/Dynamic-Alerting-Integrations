---
section: Fixed
topic: docs
issues: []
created: 2026-12-27T03:34:21+00:00
---
- **多叢集整合指南重寫，並修正中央評估時 Kubernetes 告警不會響（federation-integration）**：舊版指南讓中央載入整份 Kubernetes 規則包，邊緣卻不送它要讀的 `kube_*` 序列，所以 CPU、記憶體、重啟這類告警都不會響，每個租戶只會收到一條 `PodStateMetricsMissing`。**照舊版部署的，請依新指南的「步驟 4」用 `da-tools rule-pack-split` 把這個規則包拆到邊緣**，並讓每個邊緣從中央拉 `tenant_metadata_info`、中央的 `match[]` 排除它。另外修正：拆分後的檔案是 `.yaml`，掛載時鍵名要寫成 `.yml` 才會載入；邊緣評估不會減少送到中央的資料量；範例不再假設 namespace 以 `db-` 開頭。租戶 exporter 與 threshold-exporter 的抓取設定改連到「接上你自己的 Prometheus」，不再各抄一份。`TenantExporterJobAbsent` 的 `runbook_url` 改指那一頁。
