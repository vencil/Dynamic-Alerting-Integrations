---
section: Fixed
topic: da-tools
issues: [5235]
created: 2026-12-26T07:30:00+00:00
---
- **`patch-config` 寫入的閾值加上引號（[#5235](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5235)）**：先前寫成 `key: 70`，會被 `validate-config` 判為未加引號而不通過；現在寫成 `key: "70"`。`_` 開頭的保留鍵照舊。先前已寫成沒有引號的值，用同一個數字再寫一次不會變，要自己補引號。
