---
section: Changed
topic: rule-packs
issues: [4990]
breaking: true
created: 2026-12-20T10:04:45+00:00
---
- **⚠️ breaking：Kubernetes 規則包只判定 conf.d 宣告的租戶（rule-pack-kubernetes；[ADR-402](docs/adr/402-tenant-mapping-topologies.md)；[#4990](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4990)）**：租戶 namespace 改以 `tenant_metadata_info` 整理出的 `tenant:namespace_declared:info` 相交認定，不再寫死 `namespace=~"db-.+"`。升級後，沒在 conf.d 宣告的 `db-*` namespace 不再有 Kubernetes 告警；宣告了、namespace 不是 `db-` 開頭的租戶開始被判定；但平台附的抓取設定以 `db-` regex 預先篩選 namespace，這類租戶要有資料，須把該 regex 擴到涵蓋它們的 namespace。其中設了 custom disk recipe 的租戶，抓不到磁碟資料時會由 `CustomRecipeDiskInert` 指出。多叢集分層評估：邊緣要加 federation job 從中央拉 `tenant_metadata_info`、中央從邊緣拉資料時排除它（[Federation 整合指南](docs/integration/federation-integration.md) §8.4）；沒拉到時中央的新告警 `KubernetesTenantScopeMissing` 會響，`da-tools rule-pack-split` 以 NOTE 與 `validation.edge_central_inputs` 列出邊緣要拉的序列。
