---
section: Fixed
topic: tools
issues: []
created: 2026-12-12T04:43:46+00:00
---
- **`da-guard --help` 列出全部子命令（da-guard）**：根用法過去漏列 `compile-custom-alerts`、`metric-labels`、`confd-encode`、`confd-decode`、`confd-split` 五個子命令，現在每個都有用法行與一句說明；新增的子命令若沒列進根用法，測試會擋下。
