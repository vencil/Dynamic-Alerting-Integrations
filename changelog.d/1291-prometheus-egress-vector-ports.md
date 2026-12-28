---
section: Fixed
topic: platform
issues: [1291, 4869]
created: 2026-10-31T16:49:47+00:00
---
- **Prometheus 的 egress NetworkPolicy 放行叢集內任何 Pod 的 TCP 埠（[#1291](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1291)、[#4869](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4869)）**：`k8s/03-monitoring/network-policies.yaml` 的 `allow-prometheus-egress` 原本逐一列埠，租戶的 exporter 只列了 MySQL 的 9104，Vector 的 9598、9599 也沒列。叢集的網路外掛會執行 NetworkPolicy 時（例如 Calico），PostgreSQL、Redis 等其他 exporter 都抓不到，相關告警不會響。抓取埠由 Service 的 `prometheus.io/port` 決定，列不完，所以改成不限埠；叢集外的位址和以前一樣，只放行 6443（Kubernetes API）。裝過這份檔案的，重新套用一次即可。
