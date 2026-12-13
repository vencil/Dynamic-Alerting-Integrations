---
section: Fixed
topic: portal
issues: [4783]
created: 2026-12-13T10:33:29+00:00
---
- **portal 的六支步驟精靈共用一套步驟機制，RBAC 與 Operator 精靈不能再從步驟列跳過檢查（da-portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：RBAC 設定精靈與 Operator 設定精靈的步驟列原本可以直接點到任何一步，沒有群組、沒有權限也能走到檢視與匯出。現在六支精靈（告警規則建構、路由追蹤、CI/CD、部署設定、RBAC、Operator）的步驟列都只能回到已經走過的步驟，往後一律經「下一步」，由它檢查這一步是否完成；步驟列的外觀也統一成同一種。
