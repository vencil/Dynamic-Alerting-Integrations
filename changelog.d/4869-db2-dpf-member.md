---
section: Fixed
topic: rule-packs
issues: [4869]
breaking: false
created: 2027-01-01T10:17:16+00:00
---
- **DB2 DPF（分區資料庫）要用環境變數 `DB2NODE` 指定每個 exporter 讀哪個 member（rule-packs；[#4869](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4869)）**：`rule-packs/exporters/db2.yaml` 原本說用連線字串指定，實測無效：同一台主機上的 exporter 都會讀到同一個 member，其他 member 沒有監控，也不報錯。**跑 DPF 的請替每個 exporter 設 `DB2NODE=<member 編號>`**，再用 `VALUES CURRENT MEMBER` 確認。查詢與告警本身不變。pureScale 仍沒有實測過。
