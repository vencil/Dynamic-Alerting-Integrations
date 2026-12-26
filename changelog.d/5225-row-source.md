---
section: Fixed
topic: da-guard
issues: [5225]
created: 2026-12-26T04:00:00+00:00
---
- **退役鍵名的鍵判決少掉兩種沒有來源檔的列（da-guard；[#5225](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5225)）**：平台把 `mysql_threads_running` 設成 `disable`、租戶只寫退役鍵名 `mysql_cpu` 時，`key-verdict` 原本多一列租戶沒寫的 `mysql_threads_running`（`disable_noop` 警告、沒有檔案），現在只留租戶那一列。租戶檔兩個鍵名都寫、現役那行已過期時，`mysql_cpu` 那列現在帶來源檔；若兩個鍵名的序列因此相撞，`series_collision` 指向實際服務的那一行。擋不擋與結束碼不變；`served-values` 與 exporter 的 `/metrics` 不變。
