---
section: Changed
topic: tools
issues: []
created: 2026-12-01T15:30:00+00:00
---
- **`platform-data.json` 重新生成時，`generated` 不再跟著變（tools）**：`generated` 原本每次生成都改寫，任兩支都重新生成這個檔案的 PR 就在這一行上衝突。現在 `make platform-data` 在租戶在舊時間點與現在的答案相同（也就是中間沒有 `expires:` 到期）時保留檔案已記錄的 `generated`。`--check` 的比對與行為不變。
