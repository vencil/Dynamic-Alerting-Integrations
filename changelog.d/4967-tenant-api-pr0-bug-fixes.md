---
section: Fixed
topic: tenant-api
issues: [4967]
created: 2026-12-18T16:40:45+00:00
---
- **tenant-api：啟動錯誤不再被 log 等級吞掉、async 佇列滿改回 503、`--reload-interval` 非正值改為用法錯誤、唯讀 git 逾時不再刪寫入鎖（[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：`TA_LOG_LEVEL=warn|error` 時，啟動失敗（`FATAL:`）原本不印任何字就以 1 結束，現在一律以 ERROR 印出；`_rbac.yaml` 沒有規則的提示改為 WARN。`?async=true` 的批次在工作佇列滿時不再卡住整個任務管理（含 `GET /tasks/{id}`），改回可重試的 503 `WRITE_OVERLOADED`（附 `Retry-After`）。`--reload-interval` 給 0 或負值時以 2 結束並說明原因，不再在啟動後 panic。預覽、啟動檢查與帳號登記表的唯讀 `git` 指令逾時時，不再刪掉正在寫入的 `index.lock` 等鎖檔；PR 模式批次在暫存工作樹開不起來時，也會刪掉剛建立的本地分支。`net/http` 自身的錯誤行（例如 handler panic 的 `http: panic serving`）改以 WARN 印出，`TA_LOG_LEVEL=warn` 時不再被濾掉。讀取租戶 federation 子集改用請求的 context：用戶端中途斷線時不再繼續讀 state store。
