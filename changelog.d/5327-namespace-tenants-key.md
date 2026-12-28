---
section: Added
topic: exporter
issues: [5327]
breaking: false
created: 2026-12-28T14:37:41+00:00
---
- **平台可以宣告 namespace 屬於哪個租戶（exporter、da-guard）**：根目錄 `_defaults.yaml` 新增 `namespace_tenants:`（例如 `shop-read: shop`），exporter 以 `da_tenant_namespace{tenant, tenant_namespace}` 送出每個租戶的 namespace；沒寫的租戶是與 ID 同名的 namespace。租戶檔寫這個區段不生效，所以租戶不能認領別人的 namespace。租戶沒宣告、名稱不合法時，da-guard 報 `namespace_tenants_unread`。⚠️ Kubernetes 規則包、自訂告警與檢查工具還沒改讀這份對照，仍以同名判定；會在後續版本一起改。
