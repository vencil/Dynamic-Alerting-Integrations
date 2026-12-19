---
section: Changed
topic: rule-packs
issues: [4989]
created: 2026-12-19T15:19:39+00:00
---
- **每個 rule pack 的顯示名、分類、exporter 簡稱、必選／預設開啟與建議搭配只寫在 `rule-packs/pack-catalog.yaml`（rule-packs；[#4989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4989)）**：platform-data、portal 離線備援、rule-pack 統計與庫存表、ALERT-REFERENCE 標題、`da-tools init` 的 pack 清單與 scaffold 的 pack 顯示都改讀這份目錄（schema 在 `docs/schemas/pack-catalog.schema.json`），各自的手寫表格移除；顯示名因此統一（例如「MariaDB / MySQL」「Oracle Database」「IBM DB2」「Apache Kafka」「Platform Self-Monitoring」），`liveness` 在 ALERT-REFERENCE 有了正式標題，`da-tools init` 也把它列為自動啟用。`threshold-registry.yaml` 的 `packs.<pack>` 不再寫 `display`、`default_on`、`rule_pack_file`，`critical_of` 改由讀取端推導、寫在檔裡會被擋。`check_threshold_registry.py --ci` 另外檢查目錄的 pack 集合等於出貨的 pack 檔、registry 的 pack 都在目錄裡、平台 pack 都是必選。
