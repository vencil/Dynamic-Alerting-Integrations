---
section: Fixed
topic: tools
issues: [4296]
created: 2026-12-03T17:24:05+00:00
---
- **規則檔的暫存寫入失敗時是結束碼 2 加一行（[#4296](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4296)）**：讀 ConfigMap 內規則的工具（`validate_docs_versions`、`check_rulepack_sync`、`check_metric_dictionary`、`generate_platform_data` 等）會先把規則文字寫進私有暫存目錄再交給 `da-read`。暫存目錄建不出來或檔案寫不出來（磁碟滿、`ulimit -f`）時，原本是 `unexpected internal error (OSError)`；現在與找不到 `da-read` 同一類，各工具照既有方式印一行說明暫存寫入失敗，結束碼 2。
