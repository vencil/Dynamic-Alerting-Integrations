---
section: Added
topic: da-tools
issues: [5275]
created: 2026-12-27T04:44:06+00:00
---
- **`da-tools byo-check prometheus` 列出 namespace 與租戶 ID 不同名的租戶（[#5275](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5275)）**：Kubernetes 規則包只讀與租戶 ID 同名的 namespace，名稱不同時 CPU、記憶體、磁碟告警不會響，以前沒有任何提示。新增 `step8_tenant_namespace`：有宣告、但同名 namespace 裡沒有 Pod 的租戶會列名並 `warn`，不影響結束碼。沒抓 kube-state-metrics 時是 `skip`。工作負載不在叢集裡的租戶可以忽略這個警告。
