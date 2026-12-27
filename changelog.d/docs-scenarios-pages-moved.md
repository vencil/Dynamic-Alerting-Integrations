---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-27T23:30:00+08:00
---

- **文件：情境目錄的頁面搬到用得到的地方（docs、rule-packs、portal；[#5234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5234)）**：「同一 Alert、不同語義」併進[通知路由](docs/integration/notification-routing.md)的「讓 NOC 看到不同的說明」；[租戶上線到下架](docs/integration/tenant-lifecycle.md)與[依版本設不同的閾值](docs/integration/version-aware-thresholds.md)搬到 `docs/integration/`，後者重寫得更短；[動手實驗](docs/getting-started/hands-on-lab.md)搬到 `docs/getting-started/`。`VersionAwareThresholdInert` 的 `platform_runbook_url` 改指新位置；已部署的舊規則仍連到舊網址，那裡留了一頁說明新位置。
