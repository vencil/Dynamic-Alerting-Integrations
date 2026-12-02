---
section: Changed
topic: tools
issues: []
created: 2026-12-01T15:30:00+00:00
---
- **`platform-data.json` 重新生成時，沒變的欄位不再跟著變（tools）**：`generated` 與每個租戶的 `last_config_commit` 原本每次生成都改寫，任兩支都重新生成這個檔案的 PR 就在這兩種行上衝突。現在 `make platform-data` 在租戶資料沒變時沿用檔案已記錄的值：租戶在舊時間點與現在的答案相同（也就是中間沒有 `expires:` 到期）就保留 `generated`；租戶其餘內容沒變就保留它的 `last_config_commit`，所以這個欄位表示「最後一次改動該租戶設定的 commit」，不再是生成當下的 HEAD。`--check` 的比對與行為不變。
