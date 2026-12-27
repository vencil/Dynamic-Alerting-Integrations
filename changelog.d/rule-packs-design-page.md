---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-27T10:55:00+00:00
---
- **規則包設計頁改寫為「Rule Pack 怎麼組成」**：先用一個真實規則包說明三段規則（正規化、閾值、告警）各做什麼，再列每個規則包的內容。每個規則包一個 ConfigMap 的理由、中英文通知怎麼選欄位、JVM GC 用次數還是時間判斷，各縮成一節。移除虛構的團隊分工表；誰負責哪個檔以 `.github/CODEOWNERS` 為準。
