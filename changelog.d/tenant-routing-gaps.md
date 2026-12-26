---
section: Changed
topic: routing
issues: []
created: 2026-12-26T21:30:00+08:00
---
- **`_routing_profile` 指向不存在的 profile 改為擋下（⚠️ breaking；generate-routes、tenant-api、`check_routing_profiles`）**：原本只印 WARN，該租戶的告警悄悄落回繼承的路由，或完全沒有路由。現在 `generate-routes --validate` 結束碼 1，經 tenant-api 的寫入也被拒；升級前先跑一次 `--validate`，補上 profile 或刪掉引用。同時，`da-tools init` 的下一步、產出的 CI 標頭與文件明講管線只檢查路由、不會載入 Alertmanager；Tenant Manager 連上 tenant-api 時不再畫出永遠是「—」的路由與指標數。
