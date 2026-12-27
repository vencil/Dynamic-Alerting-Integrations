---
section: Changed
topic: tenant-api
issues: [4839]
breaking: true
created: 2026-12-14T16:40:00+00:00
---
- **⚠️ breaking：群組成員改成子資源，`PUT /api/v1/groups/{id}` 不再整份取代成員（tenant-api、portal；[#4839](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4839)）**：新增 `PUT`／`DELETE /api/v1/groups/{id}/members/{tenant}`，一次增刪一個成員、冪等（已是成員／不是成員都回 200、不寫入），只需對該成員有寫入權、且看得到群組，回應與 `GET` 同形狀；移除最後一個成員回 409 `GROUP_LAST_MEMBER`，請改刪除群組。既有群組的 `PUT` 帶 `members`（含 `[]`）回 400 `INVALID_BODY`，`PUT` 只用來建立群組（`members` 必填）或改 label／description／filters，修改只需對任一現有成員有寫入權；「對全部成員都要有寫入權」只留給 `DELETE /groups/{id}`。`source_hash`／`X-DA-Base-Hash` 不再涵蓋成員，`source_hash_withheld` 移除。遷移：改成員的 client 改呼叫子資源；Tenant Manager 與 `offboard-tenant` 的指引已改用它。
