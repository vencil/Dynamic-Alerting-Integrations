---
section: Changed
topic: confd-family
issues: [4477]
created: 2026-12-07T05:20:00+00:00
---
- **⚠️ BREAKING：`da-tools init --deploy helm` 的 apply 改由 conf.d 切片部署（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：產生的 apply 先跑 `da-tools guard confd-split`，server-side 套用切片，再以 `-f environments/prod/values.yaml -f <切片清單>` 執行 `helm upgrade`。`environments/prod/values.yaml` 改為空的 mapping，不再帶 `thresholdConfig.tenants`，租戶設定只寫在 conf.d。`helm upgrade` 之前先確認釘住的 chart 認得 `thresholdConfig.configMaps`，不認得就失敗。GitLab 拆成 `split-config` → `apply-shards`（手動）→ `apply` 三個 job，helm 模式多宣告 `DA_KUBECTL_IMAGE`。`--deploy kustomize` 不變。遷移：把 values 檔裡的租戶搬回 conf.d，換上新的 apply 步驟（見 [GitOps CI 整合 §3.2](docs/scenarios/gitops-ci-integration.md#32-helm)）。
