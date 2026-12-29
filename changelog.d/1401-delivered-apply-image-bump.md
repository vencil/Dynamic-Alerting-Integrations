---
section: Security
topic: da-tools
issues: [1401]
breaking: true
created: 2026-09-28T11:26:30+00:00
---
- **`da-tools init` 產生的 GitLab 部署 image 升版（[#1401](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1401)）**：kustomize 路線的 `DA_KUBECTL_IMAGE` 由 `alpine/k8s:1.34.9` 改為只含 kubectl 的 `alpine/kubectl:1.38.0`（不再帶 Python、krew 等用不到的工具與其漏洞），部署步驟改用 kubectl 內建的 `kubectl kustomize`；⚠️ 預設支援的叢集版本變為 1.37–1.39（helm 路線套用設定切片也用這個映像，同樣受影響），較舊的叢集請覆寫 `DA_KUBECTL_IMAGE`（例如 1.36 的叢集用 `alpine/kubectl:1.37.4`）；helm 路線改用 Helm 4：`DA_HELM_IMAGE` 由 `alpine/helm:3.21.3` 升到 `alpine/helm:4.3.3`，GitHub 路線安裝同一版。⚠️ Helm 4 的 `--wait` 改以 kstatus 判斷資源就緒；Helm 3 裝的 release 可直接用 Helm 4 升級（依上游說明不需遷移），升級時沿用原本的 client-side apply。只影響之後新產生的專案；既有專案的 CI 變數不會自動改變，需要重跑 `da-tools init` 或自行改那個變數。
