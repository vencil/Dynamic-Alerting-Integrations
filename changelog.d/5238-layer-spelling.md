---
section: Fixed
topic: da-guard
issues: [5238]
created: 2026-12-26T07:00:00+00:00
---
- **租戶與下層用不同鍵名寫同一個閾值時，鍵判決不再誤擋（da-guard；[#5238](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5238)）**：租戶檔寫 `mysql_cpu`、子樹 `_defaults.yaml`、`profiles:` 或根目錄檔的 `tenants:` 寫 `mysql_threads_running`（或反過來），而租戶那行已過期或是 `null` 時，`key-verdict` 可能對那行報 `not_served` error，並多一列沒有檔案的另一個鍵名。現在只有一列，判決與兩邊用同一種鍵名時相同。例外是下層同一份 map 把兩種鍵名都寫上（照舊會擋），以及子樹裡送不出去的帶維度鍵（照舊會擋，仍是兩列）。讀這份判決的 `validate-config`、路由產生器與 tenant-api 因此不再擋下這種設定；`served-values` 與 exporter 的 `/metrics` 不變。**升級時**：`da-tools explain-keys --assert` 的預期檔若記了這些列，確認差異後重新產生。
