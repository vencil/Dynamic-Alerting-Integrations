---
section: Added
topic: exporter
issues: [2069, 2132, 4042]
created: 2026-09-27T01:14:05+00:00
---
- **exporter 新增 `GET /api/v1/config/identity`（exporter；[#2069](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2069)、[#2132](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2132)）**：給機器讀的 JSON 契約（`schema: 1`），回報目前服務的那一版設定的 `config_hash` 與因無法 parse 而被排除的檔案 `parse_failed`。`config_hash` 涵蓋檔名與讀不到的項目，改名、搬目錄也會變（[#4042](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4042)），`da-guard parse-tree` 回報同一個值。
