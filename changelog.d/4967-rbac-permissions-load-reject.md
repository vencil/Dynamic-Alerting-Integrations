---
section: Changed
topic: tenant-api
issues: [4967]
breaking: true
created: 2026-12-18T23:57:38+00:00
---
- **`_rbac.yaml` 規則的 `permissions` 空白或含未知值時載入即拒收（tenant-api；[#4967](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4967)）**：⚠️ breaking。每條規則的 `permissions` 須至少一個值，且只能是 `read`、`write`、`admin`（大小寫須相符）；不寫、寫成 null 或空清單、或含其他值（例如 `readonly`），啟動即失敗，熱更新則保留上一份設定並記 WARN。先前這類規則照常載入、不授予任何權限卻仍算命中呼叫者，列表端點因此會列出以 id 讀取時回 403 的租戶。`docs/schemas/rbac.schema.json` 同步收緊（`permissions` 必填、非 null、至少一項），升級前請以**目標版本**的 tenant-api 映像，對**實際要部署**的 `_rbac.yaml` 執行 `tenant-api config check --kind rbac`：舊版 binary 會放行空的 `permissions`，查不出問題；chart 是單副本、`Recreate` 部署，新 pod 拒收設定時沒有舊 pod 接手，服務即中斷。
