---
section: Changed
topic: custom-alerts
issues: [5327]
breaking: false
created: 2026-12-28T15:50:00+00:00
---
- **自訂告警依宣告決定 namespace 屬於哪個租戶（custom alerts）**：`_custom_alerts` 讀 `kube_*`、`kubelet_*`、`container_*` 時，租戶改從 `namespace_tenants:` 的宣告取得，沒宣告的照舊用同名。編譯出的規則包自帶對照（`custom:tenant_namespace:info`），不必裝 Kubernetes 規則包。舊的規則包仍以同名判定，請用新版 da-tools 重新編譯；`compile-custom-alerts --check` 會指出過舊的檔案（語意等級 7）。
