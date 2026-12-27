---
section: Changed
topic: tenant-api-rbac-identity
issues: [962]
breaking: true
created: 2026-12-15T23:49:05+00:00
---
- **⚠️ breaking：`GET /api/v1/me` 的 `accessible_environments`／`accessible_domains` 分得出「不設限」與「零存取」（tenant-api、portal；[#962](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/962)）**：兩欄改為一定出現（spec 標為 required）：`["*"]` 表示該軸不設限、`[]` 表示該軸沒有任何存取、其餘是可見的確切值。先前兩種情況都序列化成欄位不存在，portal「存取範圍」面板把零存取的人顯示成「全部」；現在 `[]` 顯示「（無）」，缺欄位（舊版伺服器）顯示「（伺服器未回報）」。讀這兩欄的自製客戶端：把「欄位不存在＝全部」改成「含 `"*"`＝全部」。`_rbac.yaml` 規則的 `environments`／`domains` 寫了字面值 `"*"` 改為載入失敗（這兩軸是精確比對，原本只會匹配標成 `*` 的租戶；「全部」的寫法是省略該欄位）。
