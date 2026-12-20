---
section: Fixed
topic: rule-packs
issues: [4989]
created: 2026-12-20T06:00:00+00:00
---
- **閾值 key 的說明不再夾帶開發歷程（rule-packs；[#4989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4989)）**：`threshold-registry.yaml` 中 MariaDB、Redis、MongoDB、Elasticsearch、DB2 幾個 key 的 `desc` 拿掉內部代號（`#1196 C`、`WS5-P0-a` 等），改寫成現況，例如註明告警讀的是哪個名稱、舊名不會被讀。這段文字會出現在 portal 的閾值說明、pack 檔頭的生成區塊與 scaffold 輸出。hook `rulepack-header-history` 改為檢查 pack、registry 與 recipe 檔中的每一行註解，不只檔頭。文件裡沒有機制維護的 Rule Pack 數量（「16 個規則包」等）一併拿掉，數量以 README 徽章與產生的 `rule-packs/README.md` 為準。
