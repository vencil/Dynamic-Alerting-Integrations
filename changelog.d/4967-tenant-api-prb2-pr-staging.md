---
section: Changed
topic: tenant-api
issues: [4967]
created: 2026-12-18T20:42:57+00:00
---
- **tenant-api：PR 模式單筆寫入改在暫存 worktree 裡完成，退役 `BASE_RESTORE_FAILED`；PR 批次驗不過的那筆改為逐筆 422（[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：行為變更。PR 模式的 `PUT /api/v1/tenants/{id}` 與批次一樣，在暫存 git worktree 裡從最新 base 切分支、寫檔、判定、commit（含 rendered 切片）、push；服務中的工作目錄不再切到 feature 分支；500 `BASE_RESTORE_FAILED` 從錯誤契約、portal 錯誤表與 OpenAPI 移除。服務目錄中租戶檔位置是未追蹤的非一般檔（FIFO、目錄等）時，PR 寫入不再回 409 `TENANT_CONFIG_NOT_LOADABLE`，照常寫進 PR、該項目原地保留。push 前請求被取消時，單筆同批次不 push、回可重試的 503。舊版留在 PR 分支的服務目錄，啟動時拉回 base 一次；拉不回時第一筆直寫再試並回 503 `TREE_NOT_ON_BASE`（重試即可），之後不再每筆檢查。PR 模式批次（`POST /api/v1/tenants/batch`、`POST /api/v1/groups/{id}/batch`）拿掉在本機樹上的預檢：合併後的檔驗不過（如沿用的 `_custom_alerts` 不合法）、或在本機樹上解析租戶檔位置失敗（同一 id 兩種拼法並存以外的情況）時，不再整個請求回 500 `INTERNAL_ERROR`，改在最新 base 上判定，同其他拒收回 422 `rejected`，該筆帶 `code`、其他筆 `not_applied`。PR 寫入在只 checkout conf.d 與上層 `.gitignore` 的暫存 worktree 裡 commit、push：hook 只看得到這些檔，相對路徑的 `core.hooksPath` 不生效（預設 `.git/hooks` 照跑）；上層 `.gitignore` 排除的新租戶檔改為拒收。分支命名、push 與 forge 的錯誤碼、no-op 回應不變。
