---
section: Removed
topic: rule-packs
issues: [5089]
breaking: true
created: 2026-12-23T00:00:02+00:00
---
- **⚠️ breaking：移除 `MongoDBHighPageFaults`（[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：連同 recording rule `tenant:mongodb_page_faults:rate5m`。WiredTiger 自己管理快取，page fault 次數不能可靠指出快取不足（MongoDB 文件也說零星的 page fault 不代表有問題），固定的每秒 100 次容易誤報。外部 Alertmanager 若有比對這個 alertname 的 route、inhibit 或 silence，刪掉即可；記憶體壓力看 kubernetes 規則包的容器記憶體告警。
