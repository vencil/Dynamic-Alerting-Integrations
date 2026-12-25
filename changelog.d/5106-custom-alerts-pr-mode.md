---
section: Added
topic: tenant-api-custom-alerts-pr
issues: [5106]
created: 2026-12-25T06:00:00+00:00
---
- **PR 模式可以從頁面編輯自訂告警（tenant-api、portal；[#5106](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5106)）**：`PUT /api/v1/tenants/{id}/custom-alerts` 在 PR 模式以前回 501，現在開一支 PR／MR，回 `status: pending_review` 與 `pr_url`、`pr_number`；`X-DA-Base-Hash` 與遠端最新的 base 比對，租戶已有待審 PR 時回 409 `PENDING_PR_EXISTS`。編輯視窗顯示「尚未生效」與 PR 連結，不再當成已儲存。沒有回應再用到的錯誤碼 `NOT_IMPLEMENTED` 移除。寫入權限在寫入鎖內對實際要寫的那份設定再判一次，直寫模式也一樣。
