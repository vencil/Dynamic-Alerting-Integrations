---
section: Removed
topic: da-tools
issues: []
breaking: true
created: 2026-12-12T22:00:00+00:00
---
- **`opa-evaluate` 送給 OPA 的 input 不再帶 `platform_version`（da-tools）**：這個欄位一直是寫死的 `"v2.3.0"`，從未跟著發版變動，映像裡也沒有可讀的平台版號來源；repo 內的 Rego 政策都沒有讀它，因此移除而不是改值。`--dry-run` 印出的 input 文件少了這個鍵，其餘欄位（`tenants`、`served`、`unserved`、`defaults`、`rule_packs`）不變。自己的 Rego 若讀 `input.platform_version`，該條件從此為 undefined，請改用自己的版本來源。
