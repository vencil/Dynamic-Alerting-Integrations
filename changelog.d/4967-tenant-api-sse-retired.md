---
section: Removed
topic: tenant-api
issues: [4967]
breaking: true
created: 2026-12-19T12:30:00+00:00
---
- **⚠️ breaking：tenant-api 移除 SSE 事件流 `GET /api/v1/events`（[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：repo 內沒有任何客戶端連它，Portal 需要時重新讀取 API，寫入以 `X-DA-Base-Hash` 防覆蓋。一併移除：`--sse-heartbeat`／`--sse-write-timeout`／`--sse-max-lifetime` 旗標與 `TA_SSE_*` 環境變數（新映像遇到這些變數會拒絕啟動、exit 2，舊 chart 配新映像前先移除）、helm `tenantApi.sse`（留著會被忽略）、`tenant_api_sse_clients` gauge、錯誤契約裡只有事件流會用到的兩個 kind（`INTERNAL_ERROR` 的 `stream_unsupported`、`UPSTREAM_ERROR` 的 `server_shutting_down`；`code` 不變）。platform rule pack 的 `TenantApiSSEReconnectFailure` 告警直接刪除、不留 shim：外部 Alertmanager 有以這個 alertname 路由或靜音的 matcher 請一併刪除，它不會再觸發。
