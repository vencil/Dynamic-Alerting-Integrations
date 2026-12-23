---
section: Changed
topic: tools
issues: [5097]
created: 2026-12-23T18:00:00+00:00
---
- **`da-tools init` 產生的管線連同設定一起部署自訂告警的規則（tools；[#5097](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5097)）**：`--deploy kustomize` 把規則提交成 `kustomize/base/rendered/custom-alert-rules.yaml`，`--deploy helm` 在 apply 時產出並套用；兩者都是 ConfigMap `prometheus-rules-custom-alerts`，你的 Prometheus 要掛載它。`da-render.yaml` 新增選填鍵 `custom_alert_rules`（`configmap`／`none`），tenant-api 寫入時依它一起重編規則。
  用 Prometheus Operator 或不想由管線產出時，init 給 `--custom-alert-rules none`。規則超過一個 ConfigMap 的 1 MiB（約 360 種 shape）時整次切分會拒絕。
  既有 repo 沒有這個鍵就不產出、行為不變；啟用步驟見 [GitOps CI 整合 §3.1](docs/scenarios/gitops-ci-integration.md#自訂告警規則)。
