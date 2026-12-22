---
section: Added
topic: rule-packs
issues: [5089]
created: 2026-12-22T00:00:00+00:00
---
- **新增「告警涵蓋範圍與覆蓋率基準」頁（[#5089](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5089)）**：`docs/design/alert-coverage.md`（中英）逐技術列出失效模式、對應的告警與還沒有告警的缺口。主機與叢集元件的健康明定委派給 kube-prometheus；規則包讀到這些前綴的指標時，`scrape-reachability-check` 會擋下。既有的節點 NotReady 告警（通知受影響的租戶）不變。
