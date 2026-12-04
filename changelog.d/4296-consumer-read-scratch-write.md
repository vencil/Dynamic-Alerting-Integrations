---
section: Fixed
topic: tools
issues: [4296]
created: 2026-12-03T17:24:05+00:00
---
- **規則檔的暫存寫入失敗時是結束碼 2 加一行（[#4296](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4296)）**：讀 ConfigMap 內規則的工具（`validate_docs_versions`、`check_rulepack_sync`、`check_metric_dictionary`、`generate_platform_data` 等）會先把規則文字寫進私有暫存目錄再交給 `da-read`。暫存目錄建不出來或檔案寫不出來（磁碟滿、`ulimit -f`）時，原本多半是 `unexpected internal error (OSError)`，`check_orphan_recordings`、`check_metric_group_pairs` 是 `check crashed`；現在與找不到 `da-read` 同一類，各工具照既有方式印一行說明暫存寫入失敗，結束碼 2。⚠️ `generate_alertmanager_routes` 原本在這種情況下把探測集降級為內建的 6 條、警告訊息還歸咎於 ConfigMap 讀不到，然後照常進行（`--validate` 是 rc 0，`-o` 照樣寫出）；現在在任何工作之前就 rc 2，什麼都不寫。產生器服務把它記為 da-read 的工具故障（`exec_failed`），回 503 `tool_fault`，不再把環境失敗當成該筆寫入的 findings。
