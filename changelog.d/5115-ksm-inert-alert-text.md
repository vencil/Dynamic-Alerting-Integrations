---
section: Fixed
topic: rule-packs
issues: [5115]
created: 2026-12-23T01:43:39+00:00
---
- **`VersionAwareThresholdInert` 的說明寫出完整影響（rule-packs；[#5115](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5115)）**：kube-state-metrics 沒設 `--metric-labels-allowlist=pods=[app.kubernetes.io/version]` 時，容器 CPU、記憶體與 throttle 告警對該叢集的所有租戶都不觸發，不帶版本的閾值也一樣；先前的文字只說版本專屬閾值失效。觸發條件不變，只改 annotations。
