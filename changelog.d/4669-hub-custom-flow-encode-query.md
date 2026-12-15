---
section: Changed
topic: portal
issues: [4669]
created: 2026-12-15T16:25:55+00:00
---
- **Hub 自訂流程的連結改以 `encodeURIComponent` 組 query（portal；[#4669](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4669)）**：啟動自訂流程時，`tools` 與 `lang` 兩個參數都編碼，寫法與 Hub 其他工具連結一致；loader 以 `URLSearchParams` 解碼，流程內容不變。
