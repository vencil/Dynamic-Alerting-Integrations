---
section: Changed
topic: ci
issues: [5019, 5170]
created: 2026-12-25T09:00:00+00:00
---
- **Renovate 改用 GitHub App token，不再用會過期的個人 token（[#5019](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5019)）**：每次 run 現鑄一小時的 token，需要的權限只列在 `.github/workflows/renovate.yaml`；App 少給任何一項，run 就轉紅並開票。先前的個人 token 沒有寫 issue 的權限，Dependency Dashboard 停在 2026-10-28 而 run 一直是綠的。升版 PR 與 Dashboard 改由 App 的帳號開：Dashboard 會是一張新票，舊的 #3386 不再更新；作者是 bot，CodeRabbit 不會自動審這些 PR。
