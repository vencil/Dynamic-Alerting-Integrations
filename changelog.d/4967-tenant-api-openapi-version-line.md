---
section: Changed
topic: tenant-api
issues: [4967]
created: 2026-12-19T06:00:00+00:00
---
- **tenant-api 的 OpenAPI `info.version` 跟隨 tenant-api 版號線（[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：`components/tenant-api/docs/swagger.{json,yaml}` 的 `info.version` 原本停在 `v2.8.0`，現與 chart 版號一致（`v2.9.25`）。發布時 `cmd/server/main.go` 的 `@version` 標註與兩份文件一起蓋上版號。
