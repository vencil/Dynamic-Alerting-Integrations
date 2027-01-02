---
section: Fixed
topic: da-tools
issues: []
breaking: false
created: 2027-01-02T06:09:09+00:00
---
- **`generate-routes` 不再誤拒 `min_version: null`（da-tools）**：`tls_config` 的 `min_version` 或 `max_version` 寫成不加引號的 `null` 或 `~` 時，Alertmanager 載入得了，工具卻判定不可用而不寫檔。現在照常接受，並原樣保留 `null`。讀 Prometheus 設定的工具有同樣的誤拒，一併修好。
