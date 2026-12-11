---
section: Changed
topic: confd-family
issues: [4477]
created: 2026-12-11T14:30:00+00:00
---
- **⚠️ BREAKING：`da-tools init --deploy kustomize` 改為提交 conf.d 切好的 ConfigMap 切片，pipeline 重切比對後部署（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：init 以 `da-tools guard confd-split` 把 conf.d 切成 `kustomize/base/rendered/configmaps.yaml` 與切片清單 `values.yaml`，base 只列這份 `configmaps.yaml`，`configMapGenerator` 拿掉。validate 重切並與提交的 `rendered/` 比對，不同就失敗並印出重切命令；新 pre-commit hook `da-render-shards` 在 commit 前重切。apply 先確認釘住的 chart 認得切片清單，server-side 套用 `kustomize/overlays/prod`，再以 `environments/prod/values.yaml` 與 `rendered/values.yaml` 升級 chart（因此也寫前者）；GitLab 拆成 `check-chart` → `apply-shards`（手動）→ `apply`。conf.d 切不成 ConfigMap 時 init 在寫任何檔之前拒絕。`da-tools gitops-check local --kustomize-base` 移除（帶它結束碼 2）。⚠️ tenant-api 寫入 conf.d 時不會重切，寫進這種 repo 的 commit 會被 pipeline 擋下，要重切後一起 commit。遷移：對既有專案以 `--deploy kustomize --force` 重跑 init，或照 [GitOps CI 整合](docs/scenarios/gitops-ci-integration.md) §3.1 自己換上 `rendered/` 與新的 apply 步驟。
