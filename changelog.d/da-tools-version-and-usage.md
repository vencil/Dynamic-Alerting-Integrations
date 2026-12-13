---
section: Fixed
topic: da-tools
issues: []
created: 2026-12-12T11:26:23+00:00
---
- **`da-tools --version` 讀不到 VERSION 時結束碼 2，`--help` 的 migrate 範例可照抄（da-tools）**：映像裡的 VERSION 檔存在但讀不了（權限、不是 UTF-8）時，先前印 traceback、結束碼 1（1 是「工具跑完、有發現」）；現在一行錯誤、結束碼 2，與未知命令相同。`--help` 範例 `migrate legacy-rules.yml --dry-run --triage` 用了已移除的 `--triage`、缺必填的 `--tenant`／`--owner`／`--expiry`，照抄就是參數錯誤；改為 `migrate legacy-rules.yml --tenant db-a --owner team-db --expiry 2027-03-31 --dry-run`。
