---
section: Changed
topic: tools
issues: [4434]
breaking: true
created: 2026-12-02T15:19:38+00:00
---
- **Prometheus 的 `global.external_labels` 寫了 `tenant` 會被擋下（tools；[#4434](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4434)）**：Prometheus 把 external label 加在每一則送往 Alertmanager 的告警上，`tenant` 寫在那裡會讓每一則平台告警都帶上 tenant，租戶觸發的 inhibit 就可能把它們靜音。⚠️ 行為變更：`scrape-reachability-check` 對 repo 自帶的設定報 `EXTERNAL-TENANT`；`byo-check prometheus` 多了 `external_labels_tenant`、`federation-check edge` 多了 `edge_external_tenant`，有值就失敗（結束碼 `1`）；`onboard-platform` 印一行 `WARN`，結束碼不變。
