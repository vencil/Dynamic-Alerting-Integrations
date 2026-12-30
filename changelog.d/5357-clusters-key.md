---
section: Added
topic: exporter
issues: [5357]
breaking: false
created: 2026-12-29T14:51:16+00:00
---
- **平台可以宣告有哪些叢集（exporter、da-guard、tenant-api）**：根目錄 `_defaults.yaml` 新增 `clusters:`（例如 `[edge-asia-1, edge-europe-1]`，寫各叢集的 `da_cluster`），exporter 以 `da_expected_cluster{expected_cluster}` 送出。寫了之後，租戶 `_expected_exporters` 的 `種類@叢集` 只能用清單裡的叢集，打錯字時 da-guard 報 `expected_exporter_cluster_undeclared`，tenant-api 拒收這次新加的（400；原本就在檔案裡的只提醒），所以新叢集要先由平台列入；清單裡讀不懂的項目報 `clusters_unread`。租戶檔寫這個區段不生效；沒寫 `clusters:` 時行為不變。依這份清單判斷叢集失聯的是平台規則包的 `ExpectedClusterAbsent`。
