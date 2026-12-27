---
section: Changed
topic: tenant-api-base-hash
issues: [5106]
breaking: true
created: 2026-12-25T05:00:00+00:00
---
- **整檔 `PUT /api/v1/tenants/{id}` 覆蓋既有租戶檔時必須帶 `X-DA-Base-Hash`，PR 模式也支援（⚠️ breaking）（[#5106](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5106)）**：值是 `GET` 回的 `source_hash`。沒帶，或檔案在讀取之後被改過，回 409 `CONFLICT`，不寫入；以前不帶會直接覆蓋，PR 模式帶了回 501，於是以舊內容送出的 PR 會把剛合併的變更改回去。PR 模式與遠端最新的 base 比對。新增租戶不帶。`/diff` 與直寫模式的 `/validate` 判定跟著 `PUT`；PR 模式的 `/validate` 不判雜湊（`not_judged: pr_mode`）。呼叫端要改成先 `GET` 再 `PUT`；portal 不受影響。
