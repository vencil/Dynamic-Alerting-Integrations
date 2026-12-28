---
section: Changed
topic: tenant-api
issues: [4821]
breaking: true
created: 2026-12-14T12:00:00+00:00
---
- **⚠️ breaking：request body 與 `X-DA-Base-Hash` 由路由宣告，handler 之前先判（tenant-api、threshold-exporter；[#4821](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4821)）**：路由以 `handler.JSONBody`／`RawBody`／`IgnoredBody` 宣告 body、`WithBaseHash` 宣告標頭，OpenAPI 的 body、`consumes`、標頭參數由宣告生成，body 走得到的 struct 標 `additionalProperties: false`。行為改變：不收 body 的路由（GET、DELETE、`POST /federation/accounts/backfill`，exporter 的 `/metrics`、`/health`、`/ready`）帶非空 body 回 400；JSON 路由的 Content-Type 不是 `application/json` 回 415 `UNSUPPORTED_MEDIA_TYPE`（YAML 路由照舊不看）；`binding:"required"` 欄位必須出現且非 `null`，`null` 只在 `x-nullable` 欄位收——`PUT /federation/policy` 的 `{}`、`{"whitelist":null}` 與 subset 的 `{}`、`{"metrics":null}` 以前清空，現在 400（清空送 `[]`）；不宣告 `X-DA-Base-Hash` 的路由（views、federation 的 PUT）帶了回 400；body 超量、Content-Type、JSON 形狀的錯誤先於 handler 內的檢查（handler 內權限門檻的 403、404、501、409；路由 RBAC 閘仍在最前）；遮罩 `/diff` 帶格式不合的 hash 先回 400。
