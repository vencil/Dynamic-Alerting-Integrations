---
section: Fixed
topic: portal
issues: [4760]
created: 2026-12-13T02:40:00+00:00
---
- **portal 告警預覽套用平台值（[#4760](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4760)）**：租戶沒寫、或寫成 exporter 不會讀的值的 key，若平台有出貨值（例如 `kafka_under_replicated_partitions` 的 0、`mongodb_replication_lag` 的 10），預覽改以該值模擬，並在列上註明「平台值」，和 exporter 實際送出的一致。以前省略的 key 顯示「無閾值」、永遠不會觸發；讀不懂的值顯示 UNREADABLE、只有 `_critical` 那層會觸發。寫了讀不懂的值時，列上照舊說明 exporter 不讀、照舊計入「exporter 不會讀」。沒有平台值的 key（平台宣告、要租戶自己填的）不變；其中只寫了 `_critical`、沒寫 base 的情況，exporter 會送出 critical 層，預覽仍顯示無閾值。閾值為 0 時狀態列不再顯示成 `NaN%`。預覽不模擬 `_defaults.yaml` 與 profile 對平台值的覆寫。
