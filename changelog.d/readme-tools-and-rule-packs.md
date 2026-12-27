---
section: Changed
topic: docs
issues: []
created: 2026-12-27T01:43:30+00:00
---
- **工具、rule pack 與測試目錄的 README 改寫成入口頁**：`da-tools` README 只留用途、安裝與常用情境，命令說明一律在 [CLI 參考](docs/cli-reference.md)；`rule-packs/README.md` 的 pack 清單改由 `pack-catalog.yaml` 與規則檔產生（名稱、exporter 連結、規則數合成一張表）；自訂告警 recipe、`da-portal`、`try-local`、`recipe-preview` 的說明改成先講能做什麼、再講限制。`try-local/.env.example` 移除沒有服務使用的 `TOOLS_TAG`；`tests/e2e/QUICKSTART.md` 併入同目錄 README。
