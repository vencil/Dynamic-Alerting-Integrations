---
section: Changed
topic: ci
issues: [5142, 3833]
created: 2026-12-24T16:00:00+00:00
---
- **DB2 與 Oracle 的查詢設定在 CI 對真的資料庫實跑（ci；[#5142](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5142)）**：`Exporter Queries Runtime` 檢查在同一個 job 內依序啟動 DB2 與 Oracle，以最小權限的監控帳號執行 `rule-packs/exporters/` 的查詢設定；查詢失敗，或規則讀的指標沒有輸出，就轉紅。
