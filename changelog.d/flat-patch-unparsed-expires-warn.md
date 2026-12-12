---
section: Fixed
topic: exporter
issues: []
created: 2026-12-12T07:15:20+00:00
---
- **flat 目錄的租戶檔小改後，無法解析的 `expires:` 不再從 scrape 的 WARN 消失（exporter）**：沒有 `_defaults.yaml` 的目錄，只改租戶檔時 exporter 走增量修補，修補出的設定沒有帶「這棵樹沒有限時值」的判定，scrape 讀 `expires:` 時改走舊路徑，對根層沒有預設值的鍵不再印 `WARN: invalid expires …`，要等下一次完整合併才回來。現在增量修補與完整合併給出同一個判定，該 WARN 每次 scrape 都在。served 值與 metric 不受影響。
