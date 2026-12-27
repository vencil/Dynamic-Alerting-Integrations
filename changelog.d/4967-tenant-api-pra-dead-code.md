---
section: Removed
topic: tenant-api
issues: [4967]
breaking: false
created: 2026-12-18T18:00:00+00:00
---
- **tenant-api：OpenAPI 拿掉回不出來的 409，並刪除沒有正式呼叫端的程式碼（[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：`GET /api/v1/tenants/{id}/federation` 的 OpenAPI 不再列 409——它改讀 state store 之後就不可能回這個碼。federation token 只剩 ConfigMap 儲存，JSON 檔 store 已移除（正式部署本來就只用 ConfigMap）。不再匯入 `swaggo/swag` 執行期套件、刪除沒人 import 的 `docs/docs.go`；`make api-docs` 與 CI 改呼叫同一支 `scripts/ops/gen_tenant_api_docs.sh`（釘 swag 版本），產出的 `swagger.json`／`swagger.yaml` 位元組不變。其餘是 rbac、gitops、forge 用戶端、handler 內只剩測試在用的符號，測試改走正式路徑。
