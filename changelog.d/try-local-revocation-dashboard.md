---
section: Fixed
topic: try-local
issues: []
created: 2026-12-27T13:45:00+00:00
---
- **聯邦撤銷儀表板會自動更新，狀態格顯示當下的值（k8s、try-local）**：原本是 6 小時的區間查詢，狀態最多晚 2 分鐘，頁面也不會自己更新。現在狀態格用即時查詢，每 30 秒更新一次。根 README 的管理介面連結直接開到 Tenant Manager。
