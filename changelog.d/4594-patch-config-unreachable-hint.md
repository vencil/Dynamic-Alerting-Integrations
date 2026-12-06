---
section: Changed
topic: da-tools
issues: [4594]
created: 2026-12-06T14:50:07+00:00
---
- **patch-config 讀不到 exporter pod 時說明可能的原因（[#4594](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4594)）**：apply 經 apiserver 的 `pods/proxy` 讀 exporter，這條連線是 apiserver 撥進 pod。exporter 的 NetworkPolicy 收緊來源（threshold-exporter chart 的 `networkPolicy.allowExternal: false`）而沒放行 apiserver 時，patch-config 讀不到 pod（rc 4），先前訊息只有原始 stderr。現在依 stderr 分三類加一行提示：apiserver 撥進 pod 逾時（`i/o timeout`）→ 可能是 NetworkPolicy 沒放行 apiserver；被拒（`connection refused`）→ 該 port 沒有在服務，或「拒絕而非丟棄」的 NetworkPolicy；`(Forbidden)` → 缺 `list pods`／`get pods/proxy`。kubectl 自己連不到 apiserver、或列 pod 時的撥號錯誤不給 NetworkPolicy 提示；其他錯誤不加提示，結束碼不變。放行方法依 CNI 而定，寫在[跨租戶 ConfigMap 硬化基線〈NetworkPolicy 要放行 apiserver〉](docs/cross-tenant-configmap-hardening.md#networkpolicy-要放行-apiserver)，連到 Kubernetes 與 Cilium 官方文件，並附收緊後唯讀驗證的指令；BYO／operator／VictoriaMetrics 整合文件與平台工程師指南在收緊來源那段指過去。chart 不變。
