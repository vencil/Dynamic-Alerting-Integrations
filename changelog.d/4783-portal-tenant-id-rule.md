---
section: Changed
topic: portal
issues: [4783]
created: 2026-12-13T07:28:55+00:00
---
- **portal 以 ADR-202 的租戶 id 規則判定使用者輸入的租戶 id（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：規則讀取移到 `_common/validation/tenant-id.js`（`isValidTenantId`）。Config Lint 對不合 DNS-1123 label 的租戶 key 報新規則 `invalid-tenant-id`（error）；Alert Builder 與 Routing Trace 的 `tenant` label 值不合規則時停在該步並說明規則（含 Tenant Manager 深連結 `?tenant_id=` 帶入的值）。先前唯一的讀取函式在 Operator Setup Wizard 裡被 import 卻從未呼叫，portal 實際上沒有任何地方判定。
