---
section: Security
topic: rule-packs
issues: [5140]
created: 2026-12-24T03:20:00+00:00
---
- **選用的准入政策：只有平台 namespace 能有帶平台抓取標籤的 Service（k8s；[#5140](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5140)）**：Prometheus 的 `platform-components` job 會收任何 namespace 帶 `dynamic-alerting.io/scrape: platform` 的 Service，並相信它送出的 `tenant`，所以能貼這個標籤的租戶可以替別的租戶送出閾值與維護狀態。租戶能建立或修改 Service 的叢集，請套用 [`k8s/admission/platform-scrape-label.yaml`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/k8s/admission/platform-scrape-label.yaml)（Kubernetes 1.30 以上）。⚠️ 要先替平台 chart 所在的 namespace 貼 `dynamic-alerting.io/platform=true`，否則那些 chart 的安裝與升級會被拒；步驟見 BYO Prometheus 整合指南的步驟 2。`k8s/00-namespaces/` 的 `monitoring`、`tenant-api`、`vector` 已帶這個標籤。
