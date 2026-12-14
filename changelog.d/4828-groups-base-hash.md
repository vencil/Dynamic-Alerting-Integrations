---
section: Added
topic: tenant-api
issues: [4828]
created: 2026-12-13T23:46:57+00:00
---
- **群組寫入加上樂觀鎖（tenant-api、portal；[#4828](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4828)）**：`GET /api/v1/groups`、`GET /api/v1/groups/{id}` 每個群組帶 `source_hash`；`PUT`／`DELETE /api/v1/groups/{id}` 可在 `X-DA-Base-Hash` header 送回它，群組自讀取後被改過就回 409 `CONFLICT`（帶 `current_source_hash`），不寫入。不帶 header 照舊不檢查，既有 client 不受影響；hash 只涵蓋該群組的 label、description、filters（成員的增刪見 [#4839](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4839)），改別的群組不會衝突。Tenant Manager 的改名與刪除都帶上 hash，遇到衝突時列出差異，讓使用者選擇套用到最新版本或保留最新版本。
