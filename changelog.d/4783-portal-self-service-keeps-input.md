---
section: Fixed
topic: portal
issues: [4783]
created: 2026-12-13T07:30:01+00:00
---
- **租戶自助入口切換分頁不再丟掉輸入，告警預覽換 Rule Pack 不再覆寫已編輯的設定（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：三個分頁保持掛載，切走再切回內容仍在；分頁列改為可用方向鍵操作的 tablist。告警預覽只在設定仍是上次產生的範例時跟著換，編輯過就保留並另外提供「改用範例」按鈕。Simulate 預覽收到「此部署不提供」後關閉自動 Simulate，不再每次編輯都重送。
