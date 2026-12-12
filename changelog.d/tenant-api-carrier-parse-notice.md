---
section: Fixed
topic: tenant-api
issues: []
created: 2026-12-12T04:36:44+00:00
---
- **根 `_defaults.yaml` 解析失敗改以 notice 回報，不再每個請求寫一行 ERROR（tenant-api）**：根目錄的 defaults 檔存在但解析不了時，tenant-api 的合併會略過全部平台預設值。過去每次 GET／驗證都在程序 log 寫一到三行 `ERROR: … ALL platform defaults are being ignored`；現在改為回應的 `notices` 裡一則 `platform file <檔名> exists but failed to parse, ALL platform defaults are ignored`，讀寫行為不變。exporter 本身對同一檔案的 ERROR log 與 parse-failure 指標不變。
