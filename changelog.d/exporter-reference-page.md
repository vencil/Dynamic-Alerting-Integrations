---
section: Changed
topic: docs
issues: []
created: 2026-12-27T00:07:02+00:00
---
- **threshold-exporter 的端點、旗標、環境變數與指標改由程式產生參考頁**：新增 [`REFERENCE.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/threshold-exporter/REFERENCE.md)，說明只寫在原始碼（路由表、旗標 usage、指標 HELP），改完跑 `make exporter-reference`，沒有同步時 Go 測試會失敗。README 只留部署、設定寫法與常用指標；`user_threshold`、`user_state_filter`、`user_silent_mode`、`user_severity_dedup`、`tenant_metadata_info`、`threshold_exporter_config_info` 的 HELP 文字改寫，指標名稱、label 與值不變。
