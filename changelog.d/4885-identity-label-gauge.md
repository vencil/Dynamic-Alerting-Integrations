---
section: Changed
topic: ci
issues: [4885]
created: 2026-12-25T08:43:30+00:00
---
- **exporter 查詢檔的身分 label 只准放在 gauge 上（lint；[#4885](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4885)）**：`rule-packs/exporters/*.yaml` 裡宣告 `db_name`／`dbid` 的指標若不是 gauge，`check_exporter_queries` 直接擋下。counter、histogram 送出的序列名稱與宣告名不同，空值或多值的身分原本會漏判。現有指標不受影響。
