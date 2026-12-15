---
section: Fixed
topic: portal
issues: [4838]
created: 2026-12-15T16:20:21+00:00
---
- **其餘八個工具在深色主題與 200% 縮放下通過 WCAG 2.1 AA（da-portal；[#4838](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4838)）**：Capacity Planner、Config Lint、Deployment Wizard、Glossary、PromQL Tester、Tenant Self-Service Portal 原本寫死的淺色改用 design token，深色下不再出現淺字疊白底，淺色下不到 AA 的淺灰次要文字改為 muted；Multi-Tenant Comparison 的熱圖格改為半透明色調。Rule Pack Selector 的版面色彩沒有改，只把複製後的「已複製」提示改用 success token。Self-Service Portal 路由追蹤的欄位補上標籤；Config Lint 結果清單、Deployment Wizard 產出的 values、Rule Pack Selector 的 YAML 預覽、Self-Service Portal 告警預覽的結果表這些捲動區可用鍵盤聚焦。八個工具都納入深色與 200% 縮放的 axe 掃描，Self-Service Portal 的三個分頁與 Capacity Planner 的成本分頁都在有結果的狀態下掃描。
