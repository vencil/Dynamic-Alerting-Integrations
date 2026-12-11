---
section: Security
topic: ci
issues: [3898]
created: 2026-12-09T15:29:18+00:00
---
- **release 的映像掃描涵蓋每個平台（ci；[#3898](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3898)）**：先前 Trivy 拿到的是 multi-arch index，只會掃 runner 的平台（amd64），arm64 映像未經掃描就被簽章、打正式 tag。現在 `release_publish.py image` 在簽章與 promote 之前展開候選 index，對每個平台的 digest 各掃一次，任一平台有可修的 HIGH/CRITICAL 就不發布；報告必須寫著該平台的 digest 與 os/arch，否則 rc 2。掃描改在發布動作裡面執行，release.yaml 的 trivy-action 步驟移除：Trivy 版本取自 `.devcontainer/install-trivy.sh`、不吃任何 `TRIVY_*` 環境變數、只讀該映像自己的 `components/<image>/.trivyignore.yaml`。
