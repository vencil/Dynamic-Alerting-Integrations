---
section: Fixed
topic: portal
issues: [4783]
created: 2026-12-13T11:05:00+00:00
---
- **CI/CD 精靈、CLI Playground、Recipe Builder 的租戶 id 欄位照同一條規則檢查；自助入口支援 `?tab=`（da-portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：CI/CD 精靈原本把 `Prod_DB` 默默改寫成 `prod-db` 再加入，現在拒收並顯示租戶 id 規則；CLI Playground 的租戶欄位（含 `--tenants` 的逗號清單）不合規則時標出並說明；Recipe Builder 收到不合規則的 `?tenant_id=` 時不再拿它去查 tenant-api 或寫進 YAML，改為提示已忽略。Tenant Self-Service Portal 可用 `?tab=alerts`／`?tab=routing` 直接開到該分頁，切換分頁會更新網址。
