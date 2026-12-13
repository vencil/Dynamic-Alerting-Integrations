---
section: Changed
topic: portal
issues: [4783]
created: 2026-12-13T10:28:00+00:00
---
- **portal 對 tenant-api 的請求收成一層（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：新增 `_common/api/api-request.js`（`apiRequest`／`useApiMutation`），每個回應只會是成功、錯誤回應、連不上、已取消四種之一，沒有「只在本機成功」；429 依 `Retry-After` 等一次再重試，等待提示不論結果都會清掉。`Retry-After` 改由同一個解析器讀取，只接受整數秒：`5s` 這類值不再被讀成 5 秒。
