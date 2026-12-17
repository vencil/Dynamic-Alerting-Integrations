---
section: Changed
topic: tools
issues: [4763, 4883]
created: 2026-12-15T01:00:00+00:00
---
- **`diagnose` 改從 exporter 被抓取到的 namespace 找 MariaDB Pod，不再假設 namespace 與租戶同名**：exporter 檢查的查詢改為 `min by(tenant, namespace, pod, da_cluster)`，Pod 檢查與 `kubectl logs` 依回來的 `namespace`／`pod` label 進行，N:1 租戶的每個 namespace 都會查、每個都要有 Pod（跨多叢集的租戶例外：目前 kubectl context 列不到的 namespace 不算缺），共用 namespace 時只看該租戶 exporter 指名的 Pod，不拿別的租戶的 Pod 或 Deployment 頂替；查詢沒有序列時照舊查同名 namespace。namespace 不只同名那一個時，有問題的輸出多一個 `pod_namespaces`。⚠️ 抓取契約新增 `TENANT-NAMESPACE` 與 `TENANT-POD`：`tenant-exporters` job 必須把 `__meta_kubernetes_namespace` 寫進 `namespace`、`__meta_kubernetes_pod_name` 寫進 `pod`，沒寫、`metric_relabel_configs` 又刪掉或改寫它們、或 exporter 自己的 label 能蓋過它們（例如開了 `honor_labels`）的設定會被 `check_scrape_reachability` 擋下（判定方式是把一個探測 target 交給 Prometheus 自己的 relabel 程式碼執行，新子命令 `da-read prometheus-relabel`，[#4883](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4883)）；BYO Prometheus 與 federation 整合文件的範例已補上。
