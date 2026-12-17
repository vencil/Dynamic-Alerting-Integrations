---
section: Changed
topic: rule-packs
issues: [1273]
created: 2026-12-16T17:07:10+00:00
---
- **⚠️ Breaking：每條租戶告警都帶 `alert_source: tenant`（rule-packs；[#1273](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1273)）**：平台告警選 `alert_source="platform"`、租戶告警選 `alert_source="tenant"`，兩側都是正向 matcher。label set 變了，所以套用時每條租戶告警會有一次 fingerprint 改變（一輪假 resolved 後重新 page）與一次 `for:` 重新計時，租戶看得到，建議在維護窗口套用。遷移：`alert_source=""` 從此匹配不到任何出貨的租戶告警，`tenant!=""` 照舊也撈得到 3 條平台告警。「只要租戶告警」的 route 改寫 `alert_source="tenant"`；inhibit 與 silence 的排除條件改寫 `alert_source!="platform"`（出貨的 silent-mode inhibit 已改，從舊 base 產生的設定要自己改，否則 silent mode 什麼都不抑制）。NOC route 要比對值，`alert_source!=""` 會把租戶告警也收進去而雙送。自訂告警語意等級升為 3，舊 pack 要重新編譯。見 [BYO Alertmanager 指南 §11](docs/integration/byo-alertmanager-integration.md#11-平台自監控告警的投遞)。
