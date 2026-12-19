---
section: Fixed
topic: portal
issues: [4969]
created: 2026-12-19T10:05:00+00:00
---
- **Tenant Manager 第一次載入遇到 429 時顯示重試提示（portal；[#4969](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4969)）**：第一次載入時頁面只顯示載入畫面，速率限制等待期間設定的「將於 N 秒後重試」提示不會出現，使用者只看到一直轉圈。提示現在在載入畫面上也會顯示，等待結束（重試或離開頁面）後消失。
