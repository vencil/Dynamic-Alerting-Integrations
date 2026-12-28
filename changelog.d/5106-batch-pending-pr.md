---
section: Fixed
topic: tenant-api
issues: [5106]
breaking: true
created: 2026-12-24T17:20:00+00:00
---
- **⚠️ breaking：PR 模式的批量寫入也擋重複的待審 PR，並清掉沒開成 PR 的分支（tenant-api、portal；[#5106](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5106)）**：`POST /tenants/batch` 與 `POST /groups/{id}/batch` 以前不檢查待審 PR，會替同一個租戶再開一支。現在批次裡任一租戶已有待審 PR（或另一個請求正在建立）就整批回 422 `rejected`，該筆是 `PENDING_PR_EXISTS`、訊息帶 PR 連結（呼叫者看得到時）；先合併或關閉那支 PR 再重送。push 成功但平台明確拒絕開 PR 時，tenant-api 會刪掉遠端那條分支；逾時或 5xx 無法確定 PR 有沒有開成，分支仍保留，那些租戶先視為有待審 PR，重試時向平台同步後才放行（以前重試會再開一支）；清單同步期間剛開成的 PR 也不再被同步結果蓋掉。Tenant Manager 的租戶卡片現在也顯示批量 PR 的 `PR #N`。
