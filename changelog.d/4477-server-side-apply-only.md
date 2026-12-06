---
section: Changed
topic: confd-family
issues: [4477]
created: 2026-12-06T05:28:28+00:00
---
- **⚠️ BREAKING：`threshold-config` ConfigMap 只支援 server-side apply，kustomize base 也量 1 MiB（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：client-side `kubectl apply -f` 會把整個物件存進上限 256 KiB 的 annotation，ConfigMap 還遠不到 1 MiB 就套不上去、也不點名檔案。`make configmap-assemble` 的產物與 `da-tools init --deploy kustomize` 的 base 改帶 `argocd.argoproj.io/sync-options: ServerSideApply=true`（Argo CD 對這個物件改走 server-side），產生的 pipeline 改用 `kubectl apply --server-side --force-conflicts`（git 照舊蓋過破窗改動）；assemble 原本的 256 KiB `WARN` 移除。`gitops-check --kustomize-base` 在 base 沒帶這個 annotation、或值合計超過 1 MiB 時失敗並具名最大的檔。遷移：既有 base 在 `generatorOptions.annotations` 加上它，自己的 apply 指令改加 `--server-side --force-conflicts`（見 [GitOps 部署 §3](docs/integration/gitops-deployment.md#3-configmap-assembly)）。
