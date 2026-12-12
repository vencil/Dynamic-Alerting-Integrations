---
section: Fixed
topic: exporter
issues: []
created: 2026-12-12T14:05:40+08:00
---
- **`da-guard key-verdict` 讀 Policy-as-Code 規則時解開 `<<` merge 與 alias（exporter）**：根 `_defaults.yaml` 的 `_policies` 若經 `<<` merge 寫入（整段 `_policies`、規則的 `target`、`when` 的 `target`），或 `exclude_tenants` 的項目寫成 alias，過去 key verdict 看不到，可能把規則實際會讀的 key 判為沒有讀者；Policy-as-Code 本身一直讀得到。現在兩邊用同一份 parse-tree 讀法，結果一致。
