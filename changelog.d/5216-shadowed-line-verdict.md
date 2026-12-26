---
section: Fixed
topic: da-guard
issues: [5216]
created: 2026-12-26T02:00:00+00:00
---
- **退役與現役鍵名並存時，鍵判決改指沒被採用的那一行（da-guard；[#5216](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5216)）**：現役鍵名（例如 `mysql_threads_running`）的值不是閾值（清單、非數字）時，exporter 服務退役鍵名 `mysql_cpu` 那行，判決卻要求刪掉它；現在 `unread`（`shadowed`）落在現役鍵名那行，並帶來源檔。平台預設為 `disable` 時，租戶已過期的退役鍵名原本報 `no_row` error（有時段 `disable` 的還會隨 `--at` 的時刻時擋時不擋），現在與現役鍵名一樣一律是 `disable_noop` 警告，不擋。**可能新擋下的設定**：同一租戶兩個鍵名並存且其中有 `disable`（兩行都是、時段裡有、或平台預設就是 `disable`）時，原本漏報，現在沒被採用的那行報 `unread` error，`--validate` 結束碼 1；刪掉判決指的那行即可；若生效的那行有 `expires:`，被指的那行會在到期後接手，刪掉前先確認不需要它。exporter 的 `/metrics` 不變。
