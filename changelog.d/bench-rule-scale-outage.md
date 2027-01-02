---
section: Fixed
topic: tooling
issues: []
breaking: false
created: 2027-01-01T11:45:00+00:00
---
- **效能頁的規則評估數字重新量過，比先前公布的高（docs、ci）**：先前的量測在資料庫全部停機的情境裡，每個租戶少算一則 Redis 告警；所有情境都太早取樣，也只取 2 分鐘，評估時間低估。`make bench-rule-scale` 現在會檢查每個租戶都觸發「整組停機」告警並收到通知，先等 1 小時，再取樣 Prometheus 換一輪資料區塊的 30 分鐘，停機情境另外量 Alertmanager 的記憶體峰值。[效能頁](docs/benchmarks.md#11-平台規則規則數固定評估時間隨租戶數增加)與決策者頁已換成修正後量到的數字（每個情境只跑一次）。2,500 個租戶的資料庫全部停機時，Prometheus 平均用 2.5 顆 CPU（先前 1.88 顆），請給至少 4 顆。
