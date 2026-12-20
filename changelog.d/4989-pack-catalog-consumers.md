---
section: Changed
topic: rule-packs
issues: [4989]
created: 2026-12-19T21:29:05+00:00
---
- **pack 的告警名前綴、job 名稱與出貨告警群組改由 pack catalog 與 rule pack 產生，portal 改讀目錄（rule-packs；[#4989](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4989)）**：`pack-catalog.yaml` 新增 `alert_prefix` 與 `job_names`，`check_threshold_registry.py --ci` 檢查有 unset-notice 鍵的 pack 都有前綴、job 名稱只屬於一個 exporter 種類。alertmanager 路由產生器的已知 `metric_group` 與 byo-check 的平台規則群組改由 `make rulepack-regen` 產生。blind-spot-discovery 改取 job 名稱中第一個認得的片段（`kafka-es` → kafka），不再取決於表的順序。portal：分類名改用目錄的（「Runtime」→「Runtime Environments」）；Rule Pack 選擇器的「始終包含」改依 `required`，多了 `liveness`；依賴圖 pack 間的邊改用目錄的 `suggests`（kafka／elasticsearch → jvm 改為「建議」）；容量規劃預設勾選改為 `default_on` 加必選 pack；範本庫標籤改用目錄顯示名。⚠️ 舊版 da-tools 讀到含新欄位的 `pack-catalog.yaml` 會拒收：映像內附的目錄與讀取端同版不受影響，拿舊版讀新 repo 時請一併升級。
