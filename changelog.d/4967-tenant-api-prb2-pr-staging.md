---
section: Changed
topic: tenant-api
issues: [4967]
created: 2026-12-18T20:42:57+00:00
---
- **tenant-api：PR 模式單筆寫入改在暫存 worktree 裡完成，退役 `BASE_RESTORE_FAILED`；PR 批次驗不過的那筆改為逐筆 422（[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：行為變更。PR 模式的 `PUT /api/v1/tenants/{id}` 與批次一樣，在暫存 git worktree 裡從最新 base 切分支、寫檔、交給產生器判定、commit（產生器的 rendered 切片同一個 commit 帶上）、push；服務中的工作目錄只會被重設回 base，不再切到 feature 分支，因此「push 後切不回 base」的 500 `BASE_RESTORE_FAILED` 不再出現，這個錯誤碼從錯誤契約、portal 錯誤表與 OpenAPI 移除。服務目錄裡租戶檔的位置若是未追蹤的 FIFO、目錄等非一般檔，PR 寫入不再回 409 `TENANT_CONFIG_NOT_LOADABLE`，照常寫進 PR，那個項目原地保留。push 之前請求被取消時，單筆 PR 寫入也和批次一樣不 push、回可重試的 503。舊版留在 PR 分支上的服務目錄，啟動時拉回 base 一次；拉不回時第一筆直寫會再試並回 503 `TREE_NOT_ON_BASE`（重試即可），之後的直寫不再每筆檢查。PR 模式批次（`POST /api/v1/tenants/batch`、`POST /api/v1/groups/{id}/batch`）拿掉在本機樹上的預檢：合併後驗不過的那筆不再讓整個請求回 400，而是和其他拒收一樣回 422 `rejected`，該筆 `code` 為 `BAD_REQUEST`、其他筆 `not_applied`。分支命名、`GIT_PUSH_FAILED`、`FORGE_UNAVAILABLE`、no-op 回應與提示訊息不變。
