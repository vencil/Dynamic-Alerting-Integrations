---
section: Fixed
topic: ci
issues: [4734]
created: 2026-12-13T05:00:00+00:00
---
- **Helm 的 kube-linter 檢查（`check_iac_helm.py`）現在也 lint tenant-api 不設 `gitRepoUrl` 的部署形狀（[#4734](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4734)）**：每次 render 都固定帶 `gitRepoUrl`，而 `--set` 蓋過任何 values 檔，所以 repository 已放在 pvc、走 direct 模式的部署從沒被 render 過，該形狀的 `git-gc-off` init container 也從沒被 lint 過。現在 `RENDER_EXTRA_SHAPES` 列出這類形狀，kube-linter 與夜掃映像清單的 drift 測試都從 `render_variants()` 取同一份 render 集合；findings 與 `--list` 的 variant 名稱會附上該形狀的 `--set`。新形狀只多一筆已豁免的 `no-read-only-root-fs`（tenant-api 主容器），`git-gc-off` 本身沒有 finding。
