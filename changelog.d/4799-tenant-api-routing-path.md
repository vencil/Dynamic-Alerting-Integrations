---
section: Fixed
topic: tenant-api
issues: [4799]
created: 2026-12-13T15:50:00Z
---
- **tenant-api 限流豁免與 request log 改用 chi 路由的路徑（tenant-api；[#4799](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4799)）**：探針路徑的限流豁免以前比對解碼後的 `r.URL.Path`，`GET /metric%73` 被當成 `/metrics` 豁免，chi 卻依原樣路由回 404，於是可以無限次打 404 不扣額度；也不看方法與 query，`POST /metrics` 的 405、`GET /metrics?x=1` 的 400 同樣不計數。現在只豁免這三條路由會回應的請求：不帶 query 的 `GET`，路徑改用 `handler.RoutingPath`（`RawPath` 有值用它，否則 `Path`，即 chi 路由的那一份）。request log、panic log 與錯誤 log 的 `path` 欄位也改記這一份，`/metric%73` 的 404 不再記成 `/metrics`。golangci forbidigo 在 `internal/handler`、`internal/rbac` 與 `cmd/server` 擋下直接讀 `r.URL.Path`／`RawPath`。
