---
section: Changed
topic: docs
issues: []
created: 2026-12-27T00:20:44+00:00
---
- **tenant-api 的端點、設定與指標改由程式產生參考頁**：新增 [`REFERENCE.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/REFERENCE.md)，說明只寫在原始碼（swagger 標註、設定宣告表、指標 HELP），改完跑 `make tenant-api-reference`，沒有同步時 Go 測試會失敗。README 改寫成入口頁，權限設定移到 `RBAC.md`，備份還原、啟用聯邦與檢查指令移到 `OPERATIONS.md`；平台規則包三條 tenant-api 告警的 `runbook_url` 改指新頁。部分指標的 HELP 與 `--help` 文字改寫，指標名稱、label 與行為不變。
