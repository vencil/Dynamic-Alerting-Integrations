---
section: Changed
topic: exporter
issues: [5089]
breaking: true
created: 2026-12-23T09:00:00+00:00
---
- **⚠️ Breaking：`_custom_alerts` 逐筆判定，不認得的欄位與無效的 `window` 會被拒收（exporter、tenant-api、da-tools；[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：以前一筆型別寫錯，同租戶的自訂告警全部不送；`rate` 的 `window: 0s` 讓所有租戶編不出規則；拼錯的欄位被略過，送出的是另一條告警。現在只拒收那一筆並指出欄位。`window` 必須是正的 duration：單位只有 h、m、s、ms，由大到小各寫一次。`compile-custom-alerts` 不認得某筆宣告、而覆寫會刪掉同 recipe 同 metric 的規則時，拒絕覆寫。**升級前必做**：跑新版 `da-tools validate-config`，修正列為 `custom_alert_rejected` 的條目（`90000us` 改 `90ms`，`30m1h` 改 `1h30m`）。沒修的話，**原本會響的告警會停**，之後重編也可能刪掉它的規則；修好前該租戶經 API 的任何寫入都會被拒。改寫 `window` 會換告警名，按 alertname 設的靜音要重設。
