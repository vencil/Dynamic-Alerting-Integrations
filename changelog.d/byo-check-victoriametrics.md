---
section: Fixed
topic: da-tools
issues: [5234]
created: 2026-12-27T07:32:32+00:00
---
- **`da-tools byo-check prometheus` 對著 VictoriaMetrics 不再必定失敗（[#5234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5234)）**：原本 `cluster_identity` 把 VictoriaMetrics 當成「設定讀不到」，結束碼是 2。現在改看 VM 裡每筆 `up` 有沒有 `da_cluster`：都有就通過，有缺就失敗，一筆都沒有、或有多個叢集是警告。單機版與叢集版（vmselect）都用真的 v1.146.0 驗過。
