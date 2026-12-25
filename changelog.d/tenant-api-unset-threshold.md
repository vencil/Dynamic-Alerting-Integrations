---
section: Changed
topic: tenant-api
issues: []
created: 2026-12-25T09:00:00+00:00
---
- **批次寫入的 `unset` 現在接受任何閾值鍵**：移除租戶自己寫的那一行，該鍵就回到繼承的值。以前只接受已退役的鍵與少數保留鍵。適用 `POST /api/v1/tenants/batch` 與群組批次。
