---
section: Fixed
topic: ci
issues: [3981]
created: 2026-12-03T16:52:56+00:00
---
- **`sync_schema`、`gen_recipe_contract` 的 `--check` 看得到 CRLF 的產生檔（[#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)）**：兩支讀產生檔時原本會轉換換行，CRLF 的複本讀起來與產生結果相同，`--check` rc 0、`--update` 也不改寫它。現在照磁碟上的位元組比對：CRLF 或只有 CR 換行的複本判為 `STALE`（rc 1），`--update` 一次就改寫成全檔 LF，含 `_lib_constants.py` 這類只產生其中一段的檔。
