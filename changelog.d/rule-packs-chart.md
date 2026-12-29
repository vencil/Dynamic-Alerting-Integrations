---
section: Added
topic: rule-packs
issues: []
created: 2026-12-29T22:40:00+00:00
---
- **告警規則可以用一個 Helm chart 裝好（`rule-packs`）**：以前要從這個 repo 逐一套用 17 個 ConfigMap，或用 `da-tools` 產生 PrometheusRule 再套用。現在一次 `helm install` 就裝好全部規則包，`mode` 選 ConfigMap 或 PrometheusRule。
  - 列出租戶的 namespace（`scrape.tenantNamespaces`），chart 也會產生抓取 exporter 的設定，不必手抄。
  - ConfigMap 模式仍要把掛載與 `rule_files` 加進你的 Prometheus；安裝後會印出可直接貼上的內容。
  - 物件的名稱與內容和原本相同。以前用 `kubectl apply` 套用過的，安裝時加 `--take-ownership`。
  - 安裝與參數見 [chart 說明](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/rule-packs/README.md)。
