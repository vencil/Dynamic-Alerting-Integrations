---
section: Changed
topic: confd-family
issues: [4477]
breaking: true
created: 2026-12-06T05:28:28+00:00
---
- **⚠️ BREAKING：`threshold-config` ConfigMap 只支援 server-side apply（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：client-side `kubectl apply -f` 會把整個物件存進上限 256 KiB 的 annotation，ConfigMap 還遠不到 1 MiB 就套不上去、也不點名檔案。`make configmap-assemble` 的產物改帶 `argocd.argoproj.io/sync-options: ServerSideApply=true`（Argo CD 對這個物件改走 server-side），產生的 pipeline 改用 `kubectl apply --server-side --force-conflicts`（git 照舊蓋過破窗改動）；assemble 原本的 256 KiB `WARN` 移除。遷移：自己的 apply 指令改加 `--server-side --force-conflicts`（見 [GitOps 部署](docs/integration/gitops-deployment.md#不用-init自己切設定)）。
