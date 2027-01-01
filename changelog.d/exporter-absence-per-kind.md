---
section: Changed
topic: rule-packs
issues: []
created: 2027-01-01T13:25:02+00:00
---
- **「exporter 沒有回應」的兩條規則評估變快（rule pack）**：`TenantExporterAbsent` 與 `MassExporterOutage` 改成每種 exporter 各自比對自己的指標，不再先合成一張大表。租戶越多省得越多；觸發條件與告警標籤都不變，升級不用動手。
