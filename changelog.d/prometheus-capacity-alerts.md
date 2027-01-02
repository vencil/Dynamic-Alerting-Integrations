---
section: Added
topic: rule-packs
issues: []
breaking: false
created: 2027-01-01T11:20:00+00:00
---
- **Prometheus 算不完規則、或告警送不到 Alertmanager 時會告警**：平台規則包新增兩條 warning。`PrometheusRuleEvaluationsMissed` 在某個規則群組被跳過時響，通常是 CPU 不夠；`PrometheusNotificationsDropped` 在告警送不到 Alertmanager 時響。兩條都要持續超過 5 分鐘或反覆發生才響，響的時候可能已經恢復；更短的尖峰或 Alertmanager 滾動更新不會。處理步驟見[故障排查](docs/troubleshooting.md#prometheusruleevaluationsmissed)。Prometheus 沒有抓自己的指標時，這兩條不會響；用 VictoriaMetrics 的部署改用[整合頁](docs/integration/victoriametrics-integration.md#步驟-3監控-vmalert-自己)的對應規則。
