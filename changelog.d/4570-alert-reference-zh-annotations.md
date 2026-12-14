---
section: Fixed
topic: rule-packs
issues: [4570]
created: 2026-12-13T23:00:00+00:00
---
- **中文 ALERT-REFERENCE 的觸發條件改讀 `_zh` 註解（rule-packs；[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：`generate_alert_reference.py` 過去兩種語言都取英文的 `platform_summary`／`description`，中文版 157 列顯示英文。現在中文版取同一欄位的 `platform_summary_zh`／`description_zh`，沒有中文版時才退回英文；「觸發條件不得截成半句」的守衛也對中文欄生效。`MariaDBDown`、`MongoDBDown` 的 `description_zh` 首句因此補回與英文相同的「—」斷句（告警通知的中文內文標點隨之改變）；`TenantExporterAbsent` 的 `platform_summary_zh`／`description_zh` 補回英文原文的「沒有任何」：規則以 (tenant, pack) 配對，只要還有一個 exporter 回應就不會響，原本的中文讀起來像單一 exporter 停掉就會響。
