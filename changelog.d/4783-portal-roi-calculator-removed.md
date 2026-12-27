---
section: Removed
topic: portal
issues: [4783]
breaking: true
created: 2026-12-27T05:01:51+00:00
---
- **移除 ROI Calculator 與 Migration ROI Calculator（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：兩支試算器用沒有依據的係數（例如告警去重省 40%、規則重疊 70%）算出省下的金額，不應拿來做決策。舊連結會顯示工具已退役。實測的規則數與資源對比改看[決策者評估指南](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/docs/getting-started/for-decision-makers.md)。
