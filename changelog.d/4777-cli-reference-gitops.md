---
section: Changed
topic: docs
issues: [4777]
created: 2026-12-28T01:12:41+00:00
---

- **CLI 參考頁：重寫 `generate-routes`、`config-history`、`gitops-check`、`state-reconcile`、`generator-service`、`compile-custom-alerts` 與 `tenant-verify` 七節**：中英文都改成固定順序（用途、語法、選項、規則、範例、結束碼），選項表由程式的說明產生。這些工具的 `--help` 縮短，並支援中英雙語（`config-history` 與 `gitops-check` 原本就支援）。`generator-service` 一節只留維運需要的內容：怎麼查沒有就緒、支援規模、對應的告警與指標；HTTP 介面的欄位定義以程式為準。`generate-routes` 新增一張表，列出哪種問題由哪個模式擋下。工具的行為不變。
