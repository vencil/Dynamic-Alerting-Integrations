---
section: Added
topic: tenant-api
issues: [5236]
created: 2026-12-26T12:05:16+00:00
---
- **`tenant-api state init-registry`：已有租戶的平台第一次啟用 federation（tenant-api；[#5236](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5236)）**：conf.d 已有租戶、但還沒有 AccountID 帳本時，啟用 federation 的 tenant-api 拒絕啟動，先前沒有正規途徑能建立帳本。新子命令寫入一份空帳本，`next_account_id` 是 1000 加上 `state restore` 的預設安全邊際（至少 10000）；帳本有內容、有 AccountID 高水位或有效 logs token 帶著 `account_id` 時拒絕，什麼都不寫。啟動時的防呆不變，錯誤訊息補上這條出路。以前啟用過 federation 的平台仍要用 `state restore`。步驟見 [tenant-api README](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/README.md#已有租戶的平台第一次啟用-federation)。
