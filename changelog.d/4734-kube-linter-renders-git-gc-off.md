---
section: Fixed
topic: ci
issues: [4734]
created: 2026-12-13T05:00:00+00:00
---
- **Helm 的 kube-linter 檢查（`check_iac_helm.py`）現在也 lint tenant-api 不設 `gitRepoUrl` 的部署形狀（[#4734](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4734)）**：每次 render 都固定帶 `gitRepoUrl`，而 `--set` 蓋過任何 values 檔，所以 repository 已放在 pvc、走 direct 模式的部署從沒被 render 過，該形狀的 `git-gc-off` init container 也從沒被 lint 過。現在 `RENDER_EXTRA_SHAPES` 列出這類形狀，kube-linter 與夜掃映像清單的 drift 測試都從 `render_variants()` 取同一份 render 集合；findings 與 `--list` 的 variant 名稱會附上該形狀的 `--set`。`EXEMPTIONS` 可限定到單一容器，tenant-api 的 `no-read-only-root-fs` 改為只豁免 `tenant-api` 容器；原本以整個 chart 為鍵，同 chart 的 `git-clone`、`git-gc-off` 掉了唯讀 root fs 也被這筆豁免蓋掉。不同容器犯同一項檢查，現在各算一筆。
