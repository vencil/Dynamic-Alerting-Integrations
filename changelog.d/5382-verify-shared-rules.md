---
section: Added
topic: da-tools
issues: [5382]
created: 2027-01-01T12:00:00+00:00
---
- **`da-tools verify-shared-rules` 比對共用規則與原本的規則（da-tools；[#5382](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5382)）**：讀原本的規則檔、`onboard --share-rules` 的輸出，並從 Prometheus（或 `--series` 檔案）讀各租戶現有的序列，確認兩邊的告警相同。共用規則檔要和重新產生的一致；名稱、`for`、標籤與說明文字逐條比對；閾值也涵蓋 exporter 停擺的情況；運算式用 promtool 在自動產生的資料上逐分鐘比對。結果分為已證明、以假設的標籤證明、無法證明與不一致，有不一致就以 1 結束。共用規則載入後，`--running 7d` 改為比對兩邊在 Prometheus 裡的實際表現：規則是否載入、有沒有評估錯誤、閾值是否到位，以及告警響過的時段兩邊是否一致。da-tools 映像已內含它需要的 `promtool`。用法見 [CLI 參考](docs/cli-reference.md#verify-shared-rules)。
