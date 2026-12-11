---
section: Fixed
topic: tools
issues: [4694]
created: 2026-12-11T16:43:50+00:00
---
- **`config_history` 讀回自己的 `.da-history/` 時當作呼叫端輸入判讀（tools；[#4694](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4694)）**：`log`／`show`／`diff`／`snapshot` 讀 `history.json` 改走 `_lib_input`（嚴格 UTF-8、同一物件名稱重複即拒絕），並逐筆比對 `snapshot` 寫出的形狀：欄位與型別、`id` 依序編號、檔名須為單一檔名且不重複、`changes` 的型別。不符的一律 rc 2，點名 `--config-dir` 與檔案路徑；過去重複 id、檔名帶 `../` 為 rc 0（後者讀到歷史目錄外），缺欄位、頂層不是 list、`history.json` 是目錄則為 traceback。`diff` 讀快照副本前先核對：索引記有但副本不在、內容與索引的 hash 不符、不是 UTF-8，皆為 rc 2 且不輸出任何差異；過去副本不在時 rc 0、該檔的變更被靜默略過。舊版（#1363 前）在 Windows 寫出的 CRLF 副本仍照舊比較；POSIX 上檔名含 `\` 的檔案視為單一檔名。
