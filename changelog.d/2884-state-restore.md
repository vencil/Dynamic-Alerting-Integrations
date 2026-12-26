---
section: Added
topic: tenant-api
issues: [2884, 1535, 5237]
created: 2026-10-11T11:12:21+00:00
---
- **`tenant-api state restore`：安全還原 state store 備份（tenant-api；[#2884](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2884)）**：備份就是 `kubectl get configmap tenant-api-state -o yaml`（或 dir 模式的目錄），但用 `kubectl apply` 蓋回會讓 `next_account_id` 倒退，備份後配發的 AccountID 被重發給下一個租戶（跨租戶 log 洩漏）。新子命令 `tenant-api state restore --from FILE|DIR|- [--keys k1,k2] [--dry-run]` 在 pod 內執行：帳本取現行、備份與有效 logs token 三者聯集，計數器只升不降，來源不一致時整次拒絕、不寫入；其他紀錄只有列在 `--keys` 才整筆覆蓋。dir 模式（僅供開發與 try-local）的 state store 改以 advisory flock 序列化跨行程寫入；外部寫入者須以 tenant-api 的 uid 取 `$TA_STATE_DIR/.lock` 再讀改寫，否則與其寫入重疊時會被靜默覆蓋（[#1535](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1535)）。啟用 federation 時開機另比對有效 logs token 與帳本：token 的 `account_id` ≥ 計數器或與帳本配發不一致即拒絕啟動。匯出與還原步驟（含 pod 起不來時的做法）見 tenant-api README。
