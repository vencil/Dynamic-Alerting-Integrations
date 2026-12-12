---
section: Security
topic: da-tools
issues: [4653]
created: 2026-12-12T09:00:00+00:00
---
- **`da-tools init` 產生的 GitLab 部署映像改以 digest 釘住，並由 Renovate 追上游新版（[#4653](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4653)）**：`DA_KUBECTL_IMAGE` 與 `DA_HELM_IMAGE` 由只帶 tag 改為 `<映像>:<tag>@sha256:<multi-arch index digest>`，拉取依 digest，上游把 tag 改指到別的內容時 pipeline 照樣跑原本那份映像，不會在你沒察覺時換掉 production job 裡的映像。⚠️ 把映像搬進自己 registry（mirror、air-gapped）的使用者：用 `docker pull/tag/push` 搬會改變 digest、拉不到，請改用 `skopeo copy --all --preserve-digests` 依 digest 搬，或把變數改成只帶 tag（見 GitOps CI 整合文件）。只影響之後新產生的專案。這兩個 pin 與 GitHub workflow 安裝的 helm 版本改由 Renovate 開 PR 升版（各自一支 PR、新版發布滿 3 天才提；kubectl 的 minor 要在 Dependency Dashboard 核可；不提 major），不再沒有人追。
