---
section: Added
topic: rule-packs
issues: [4391]
created: 2026-12-03T01:11:25+00:00
---
- **共用實例的 tablespace 可以交給其他租戶（rule-packs、exporter；[#4391](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4391)）**：實例擁有者在自己的 conf.d 寫 `_partition_owners`（實例、`tablespace`、精確值、目標租戶），threshold-exporter 送出 `da_partition_owner`，Oracle 與 DB2 的 tablespace recording rule 以 `on(tenant, instance, tablespace)` join 它，把序列移給目標租戶、套用該租戶的閾值；沒宣告的留給擁有者。只能寫在租戶檔或根平台檔的 `tenants:`，寫在 profile 不讀、da-guard 報 error；每個擁有者最多 500 筆；da-guard 與 tenant-api 拒收超過上限、同一分區寫兩次、交給自己或交給未宣告的租戶。`da-guard served-values` 的 `values._partition_owners` 列出實際送出的條目。新增告警 `PartitionOwnerConflict`、`PartitionOwnerUnmatched`（發給擁有者；後者只在擁有者還有其他 tablespace 序列時響，exporter 沒在回應是 `TenantExporterAbsent` 的事，須擁有者在 `_expected_exporters` 宣告 `oracle`／`db2`）。實例層級指標與存活判定仍屬擁有者。見 [ADR-040](docs/adr/040-partition-owner-join.md)。
