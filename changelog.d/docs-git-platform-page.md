---
section: Changed
topic: docs
issues: [5234]
created: 2026-12-27T06:05:00+00:00
---
- **Git 平台的登入與寫回併成一頁，並補上英文版（[#5234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5234)）**：新頁是[用 GitHub 或 GitLab 登入，並把修改寫回 Git](docs/integration/tenant-api-git-platform.md)，`vcs-integration-guide.md` 與 `gitlab-ce-sso.md` 已移除，請更新書籤。新增 GitHub 登入的步驟與群組名稱寫法（team 是 `組織:team-slug`），設定一律用 chart 參數，不再教 `export TA_*`。寫明啟動時的 token 檢查不涵蓋寫入 repo 的權限，以及 `da-tools init` 產生的 repo 必須設 `confDir.configSubdir: conf.d`。頁面上的設定範例由 `tests/helm/test_git_platform_doc.py` 實際算出 chart，參數改名會被擋下。
