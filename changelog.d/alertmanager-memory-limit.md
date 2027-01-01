---
section: Changed
topic: alertmanager-routing
issues: []
breaking: false
created: 2027-01-01T11:10:00+00:00
---
- **參考部署的 Alertmanager 記憶體上限從 128Mi 提高到 256Mi（k8s）**：500 個租戶的資料庫同時停機時，128Mi 會讓 Alertmanager 反覆被終止，通知晚到、重送，還會送出本來該被抑制的 warning。也開啟 `--auto-gomemlimit`（需要 Alertmanager 0.35 以上），快到上限時加緊回收記憶體。超過 500 個租戶，或自備 Alertmanager，請照[容量表](docs/benchmarks.md#alertmanager-記憶體)設定上限。
