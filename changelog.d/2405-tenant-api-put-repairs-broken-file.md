---
section: Fixed
topic: tenant-api
issues: [2405, 3064]
created: 2026-09-29T14:07:59+00:00
---
- **整檔 `PUT` 能修回 end-of-life 守衛讀不懂的租戶檔（tenant-api；[#2405](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2405)）**：租戶檔的 `tenants:` 區塊解碼失敗（例如值帶與內容不符的 tag）時，`PUT /api/v1/tenants/{id}` 送一份合法內容也一律回 400（`cannot read current custom alerts`），檔案只能直接改 git。原因是 end-of-life recipe 守衛要讀舊檔的用量當基線，讀不出就整個擋。這只適用於只屬於該租戶的 API 形狀檔；不是 YAML、`tenants:` 不是 mapping 或重複等其他解析不了的檔屬 git 管理（[#3064](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3064)），任何人都只能在 git 修。現在**不受任何範圍限制的平台管理員**（RBAC 規則 `tenants: ["*"]` 授予 admin，且不帶 `org-scope`、`environments`、`domains`；前綴樣式如 `svc-*` 不算）可以整份覆蓋修回（這種檔的環境與 domain 標記讀不到，[ADR-305](docs/adr/305-tenant-api-establishes-caller-identity-only-inside-its-own-pod.md) §7），舊檔基線當成**零**：body 不含 end-of-life recipe 就放行，含了照樣擋。其他呼叫者回 403、檔案不動，改 git。直寫模式下 `POST /tenants/{id}/validate` 的判定跟著呼叫者走；PR 模式的 dry-run 只檢查 body，反映不了這項限制。舊檔存在但讀取失敗（權限、I/O）仍拒絕寫入。
