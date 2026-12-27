---
section: Fixed
topic: tools-output
issues: [1583]
breaking: true
created: 2026-12-09T23:42:34+00:00
---
- **⚠️ breaking（純文字輸出）：租戶在設定裡寫的換行不能再偽造報告行（policy-engine、threshold-recommend、check_path_metadata_consistency；[#1583](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1583)）**：租戶 id、閾值 key 名與它的值、`_metadata` 欄位值帶換行時，這三支工具的純文字報告（threshold-recommend 另含 Markdown 報告）原本會原樣印出，換行後的字（例如 `[PASS] …`）落在行首，看起來就是工具自己印的。現在這些欄位裡的控制字元一律印成 `?`，每個欄位只佔一行。只有含控制字元的值會改變印法；`--json` 與寫檔的內容不變。
