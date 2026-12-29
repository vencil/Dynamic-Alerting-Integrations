---
section: Changed
topic: rule-packs
issues: []
breaking: false
created: 2026-12-29T14:49:12+00:00
---
- **判斷「租戶的 exporter 還在不在」的三條告警，評估成本降低（rule-packs）**：`TenantExporterAbsent`、`TenantExporterUndeclared` 與 `MassExporterOutage` 先把每種 exporter 的指標收成每個租戶、每個叢集一列，再比對；原本會把 `instance` 等用不到的標籤一路帶著算，而 `MassExporterOutage` 每次評估都要重算好幾遍。這三條在沒有任何故障時也是最花時間的規則，租戶越多越明顯。告警的觸發條件、標籤與說明都沒有改變，升級不用做任何事。
