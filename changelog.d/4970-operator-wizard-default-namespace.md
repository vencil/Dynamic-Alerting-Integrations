---
section: Fixed
topic: portal
issues: [4970]
created: 2026-12-19T10:04:32+00:00
---
- **Operator Setup Wizard 保留預設 namespace 時可以按 Next（portal；[#4970](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4970)）**：CRD 配置步驟的 namespace 欄位顯示預設的 `monitoring`，但精靈的狀態裡沒有這個值，使用者不改它就永遠離不開這一步。預設值改為帶進精靈的初始狀態（重置後亦同），欄位顯示的就是 Next 檢查的值；清空欄位時 Next 照舊停用。檢查清單裡「建立 Secret」那一項改顯示所選的 namespace，不再固定寫 `monitoring`。
