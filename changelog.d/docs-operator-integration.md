---
section: Changed
topic: docs
issues: [5234]
breaking: false
created: 2026-12-26T13:20:00+00:00
---
- **⚠️ BREAKING：Prometheus Operator 的四份整合頁合成一頁**：`integration/operator-prometheus-integration`、`operator-alertmanager-integration`、`operator-gitops-deployment` 移除，內容併入 `integration/prometheus-operator-integration`；`AlertmanagerNotificationsFailing` 的 `runbook_url` 改指新頁，**已部署的舊規則包要升級後連結才會恢復**。同時修正會讓設定無效的步驟：GitOps 範例原本不會同步路由 Secret，改成規則與 Secret 放同一個目錄；補上必設的 `externalLabels.da_cluster`；補上漏掉的租戶自訂告警編譯步驟（少了它，自訂告警在 Operator 模式不會響）；更正版本需求為 Prometheus Operator ≥ 0.66.0；回退不再使用套用不回去的 `kubectl get -o yaml` 備份；遷移時不再要求新舊兩邊同時送告警。整合指南導覽頁改成依現況選頁，並列出原本漏掉的頁。
