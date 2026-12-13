---
section: Changed
topic: portal
issues: [4783]
created: 2026-12-13T07:48:32+00:00
---
- **Cost Estimator 併入 Capacity Planner 成為「成本」分頁（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：成本改以容量分頁同一套估算（選定的 Rule Pack、租戶數、每租戶實例數、scrape interval、retention）算出的 exporter／Prometheus 記憶體與 TSDB 大小計價，乘以 HA 副本數；兩個分頁不會再給出互相矛盾的數字。原本的 Cost Estimator 自帶一套模型（序列數 = 租戶 × pack × 12 × 3，Prometheus 記憶體公式與其註解不符），已刪除；Prometheus 的 CPU 也改為按副本計。租戶數上限由 50 提高到 500。舊連結 `?component=cost-estimator` 導到 `capacity-planner?tab=cost`。
