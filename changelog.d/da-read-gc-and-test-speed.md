---
section: Changed
topic: da-tools
issues: []
created: 2027-01-01T01:42:47+00:00
---
- **讀 PromQL、規則檔與 Alertmanager 設定的工具啟動更快（da-tools、ci）**：工具執行 `da-read` 時改用較少的垃圾回收（`GOGC=400`），小輸入的 CPU 時間約減半；一次讀很多規則檔時，記憶體峰值會高一些。自己設了 `GOGC` 就照你的設定；產生器容器在記憶體上限下維持原本的行為。測試集裡最慢的幾支全 repo 掃描守衛也去掉重複走訪，判定不變。
