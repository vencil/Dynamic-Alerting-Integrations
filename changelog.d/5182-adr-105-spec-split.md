---
section: Changed
topic: docs
issues: [5182]
created: 2026-12-25T14:30:00+00:00
---
- **自訂告警的 ADR 只留決定與理由，規格搬到〈自訂告警規格〉（docs；[#5182](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5182)）**：宣告與寫入的細節、各 recipe 的條件與門檻、契約檔的產生物、規則載入的檢查，改寫在 `docs/design/custom-alerts.md`，節號與 [ADR-105](docs/adr/105-custom-alert-engine.md) 相同。〈Config-Driven 架構設計〉的 Custom Alerts 一節縮成摘要，並拿掉兩句與現行行為不符的敘述。沒有改任何行為。
