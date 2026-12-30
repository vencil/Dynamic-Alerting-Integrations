---
section: Added
topic: ci
issues: [4930, 5361, 5362]
created: 2026-12-29T22:20:00+00:00
---
- **PR 會標出「檢查結果已過期」，合併用 GitHub 按鈕即可（[#4930](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4930)）**：分支落後 main、而且兩邊改到同一個檔時，`Stale overlap` workflow 在 PR 上掛一個紅色的 commit status，要先更新分支；PR 或 main 一更新就重算。它目前只提醒、不擋合併。`make squash-merge PR=<N> [MERGE=1]`（`scripts/tools/dx/squash_merge.py`）從命令列做同樣的合併，遇到這種情況會拒絕。
