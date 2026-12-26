---
section: Fixed
topic: tenant-api
issues: [5210, 5170]
created: 2026-12-26T01:45:00+00:00
---
- **tenant-api 在 GitLab 19 上建 MR 偶爾被拒（[#5210](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5210)）**：GitLab 19 建 MR 時會先查來源分支是否存在，而它查的是推送後才由背景工作更新的分支清單；剛推上去的分支可能還不在裡面，GitLab 就回 400，那次寫入失敗。現在 tenant-api 收到這種拒絕會再試最多四次，前後共等 7.5 秒；其他拒絕照舊立即回報。GitLab 的背景工作積壓超過這段時間時，那次寫入仍會失敗，稍後重送即可。GitLab CE 的夜間 e2e 改用 19.7.0。
