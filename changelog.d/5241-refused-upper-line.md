---
section: Fixed
topic: da-guard
issues: [5241]
created: 2026-12-26T08:40:00+00:00
---
- **上下兩層用不同鍵名、上層的值讀不出來時，鍵判決不再多報 `not_served`（da-guard；[#5241](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5241)）**：例如 `g/_defaults.yaml` 寫 `mysql_threads_running: disable`、`g/h/_defaults.yaml` 寫 `mysql_cpu: abc`，`key-verdict` 對後者多報一個不相干的 `not_served` error；`_critical` 與帶維度的鍵也會。現在每個閾值只有最上層那行有一列，判決與兩層用同一種鍵名時相同。下層那行自己另有問題時仍保留一列；同一份檔把兩種鍵名都寫上時照舊各自判。讀不出來、而且還沒過期的值，仍由 da-guard 的主閘門拒絕；`served-values` 與 exporter 的 `/metrics` 不變。**升級時**：`da-tools explain-keys --assert` 的預期檔若記了這些列，確認差異後重新產生。
