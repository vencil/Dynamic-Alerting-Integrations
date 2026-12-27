---
section: Fixed
topic: confd-family
issues: [4869]
created: 2026-12-27T19:24:58+00:00
---
- **`da-tools init --ci gitlab --deploy helm`：kubectl 或 helm 映像以非 root 執行時，部署讀得到切片檔（[#4869](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4869)）**：`split-config` 產出的檔案權限是 0600，GitLab 還原 artifact 時照原本的擁有者與權限。把 `DA_KUBECTL_IMAGE` 或 `DA_HELM_IMAGE` 換成以別的使用者執行的映像時，`apply-shards` 在 dry-run 就以 `permission denied` 失敗，叢集沒有被改動。現在產生的 job 會先開放讀取權限再存成 artifact。已產生的 pipeline 要自己在 `split-config` 最後補上 `chmod -R a+rX ".build/threshold-config"`。
