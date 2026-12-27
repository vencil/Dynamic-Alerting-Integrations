---
section: Changed
topic: confd-family
issues: [4477, 4570]
breaking: true
created: 2026-12-11T14:30:00+00:00
---
- **⚠️ BREAKING：`da-tools init --deploy kustomize` 改為提交 conf.d 切好的 ConfigMap 切片，設定集中在 `da-render.yaml`（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)、[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：init 把 conf.d 切進 `kustomize/base/rendered/`，`configMapGenerator` 拿掉；切不成時在寫檔前拒絕。namespace 與名稱前綴只寫在 conf.d 旁的 `da-render.yaml`，以 `confd-split --render-config`讀取；kustomization 不寫 `namespace:`，pipeline 改用 `DA_RENDER_NAMESPACE`，殘留且不同的 `MONITORING_NS` 讓 apply 失敗。validate 重切比對；hook `da-render-shards` 在 commit 前重切；`confd-split` 先把行尾的 CRLF 正規化為 LF，切片與換行設定無關（行尾多個 CR 的檔拒收）；validate 比對忽略提交切片的 CR。apply 確認 chart 認得切片後，以 `-n` 帶該 namespace 先全量 dry-run 再套用 overlay、升級 chart；GitLab 拆成 `render-config`、`check-chart` → `apply-shards`（手動）→ `apply`。移除 `gitops-check local --kustomize-base`。⚠️ tenant-api 寫 conf.d 不重切。遷移：`--deploy kustomize --force` 重跑 init 並刪除 `MONITORING_NS` 變數，或照 [GitOps 部署](docs/integration/gitops-deployment.md) 手改。
