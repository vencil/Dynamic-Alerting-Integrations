---
section: Added
topic: ci
issues: [4874]
breaking: false
created: 2026-12-16T18:06:08+00:00
---
- **Grafana plugin 升版改由 Grafana 自己判斷相容性（ci；[#4874](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4874)）**：新的 `Grafana plugin smoke` workflow 在動到 k8s Grafana manifest 的 PR 上，用 manifest 釘的 Grafana 映像與 plugin 環境變數啟動 Grafana，再問它每個 plugin 是否裝在釘的版本。Grafana 12.4 會拒裝 `grafanaDependency` 不相容的 plugin，以 `GF_PLUGINS_PREINSTALL_SYNC` 啟動時整個退出，所以不必另維護相容表；Renovate 的 plugin 升版與 Grafana 映像升版都會經過它。其餘 PR 秒過，不連 grafana.com。目前是 advisory（見 `.github/required-checks.yaml`）。
