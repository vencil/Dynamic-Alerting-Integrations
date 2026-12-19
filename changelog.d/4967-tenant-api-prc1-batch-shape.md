---
section: Changed
topic: tenant-api
issues: [4967]
created: 2026-12-19T00:14:53+00:00
---
- **tenant-api：兩個批次端點的回應與拒絕文字對齊（[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：`POST /groups/{id}/batch` 的回應改為 `POST /tenants/batch` 的回應再加 `group_id`，`task_id` 兩邊都只在有任務編號時出現：PR／MR 寫回模式的群組批次不再帶 `task_id`（它從來不對應任何任務），直寫的同步與 `?async=true` 照舊帶。PR／MR 寫回模式下，沒有寫入權限的 op 訊息由 `insufficient permissions` 改為與直寫相同的 `insufficient permissions for tenant <id>`（錯誤碼仍是 `FORBIDDEN`）。同一次批次請求的權限檢查只讀一次 conf.d 根目錄的 platform 檔，每個租戶檔也只讀一次，不再隨 op 數增加。
