---
section: Changed
topic: tenant-api
issues: [4801]
created: 2026-12-13T12:22:58+00:00
---
- **⚠️ breaking：群組的 `members` 是一組可寫入的租戶（tenant-api；[#4801](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4801)）**：`PUT /api/v1/groups/{id}` 的每個成員須是可寫入的租戶 id（與 group batch 逐成員判讀同一條規則），同一租戶不得列兩次，否則 400 並點名 `members[i]`。以前只限長度，`../x`、`_defaults`、重複的租戶都照存，要到對群組跑 batch 時才逐筆被拒或跑兩次。已存的群組照常載入：group batch 對重複的成員只產生一個 op，不合法的成員仍在該筆 op 回 `INVALID_TENANT_ID`；要用 PUT 改這種群組（即使只改 `label`），要一併拿掉這些成員。
