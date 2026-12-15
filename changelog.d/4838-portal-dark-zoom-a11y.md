---
section: Fixed
topic: portal
issues: [4838]
created: 2026-12-15T16:20:21+00:00
---
- **Capacity Planner、Config Lint、Deployment Wizard、Glossary 在深色主題與 200% 縮放下通過 WCAG 2.1 AA（da-portal；[#4838](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4838)）**：四個工具原本寫死的淺色 Tailwind 色（白底卡片、淺灰文字、藍色數值）改用 design token，深色主題下卡片、表單與文字跟著換色，淺色下原本不到 AA 的淺灰文字也改為 muted；Config Lint 規則清單的嚴重度標籤在深色下改用實色底。Config Lint 的結果清單與 Deployment Wizard 產出的 values 區塊會捲動，現在可用鍵盤聚焦捲動。四個工具（Deployment Wizard 含第一步與產出畫面）都納入深色與 200% 縮放的 axe 掃描。
