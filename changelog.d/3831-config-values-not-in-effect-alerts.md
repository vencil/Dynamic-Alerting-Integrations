---
section: Added
topic: exporter
issues: [3831]
breaking: false
created: 2027-01-02T01:36:25+00:00
---
- **conf.d 裡寫了卻沒有生效的閾值，現在會告警（exporter；[#3831](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3831)）**：平台規則包多兩條 warning，不跑 CI 檢查的部署也看得到，修好後下一次重新載入就解除。
  - `ConfigRetiredThresholdKey`：升級後還有檔案在寫已退役的閾值鍵。來源是 exporter 的新指標 `da_config_retired_key{key}`，log 會說該改寫成哪個鍵，並列出檔案。
  - `ConfigValuesNotServed`：值不是數字、嚴重度打錯、排程時段寫錯，或同一個帶維度的鍵用兩種寫法各寫一次。用的是既有的 `da_config_values_not_served{reason}`。
  - 升級後馬上響時：`ConfigValuesNotServed` 的值在升級前就沒有照寫的生效；退役的鍵在舊版可能還有用，要改寫後那個門檻才會再告警。
