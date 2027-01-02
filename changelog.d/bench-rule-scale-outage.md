---
section: Fixed
topic: tooling
issues: []
breaking: false
created: 2027-01-01T11:45:00+00:00
---
- **規則效能量測少算的部分已修正，效能頁的數字等下次重跑更新（docs、ci）**：`make bench-rule-scale` 在資料庫全部停機的情境裡，每個租戶少算一則 Redis 告警；所有情境都太早取樣，也只取 2 分鐘，評估時間會低估。現在會檢查每個租戶都觸發「整組停機」告警並收到通知，先等 1 小時，再取樣 Prometheus 換一輪資料區塊的 30 分鐘，停機情境另外量 Alertmanager 的記憶體峰值。[效能頁](docs/benchmarks.md#11-平台規則規則數固定評估時間隨租戶數增加)已註明目前的數字偏低。
