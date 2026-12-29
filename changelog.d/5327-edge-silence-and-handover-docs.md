---
section: Changed
topic: docs
issues: [5327]
breaking: false
created: 2026-12-29T14:10:00+00:00
---
- **多叢集指南補上實測到的兩件事**：一個邊緣整個停掉時中央預設沒有告警，要用 `種類@叢集` 宣告 exporter 才會響；用 remote write 時把 namespace 改給別的租戶，新租戶的 Kubernetes 告警要重新等滿 `for:`。
