---
section: Security
topic: ci
issues: [4327]
created: 2026-12-06T22:00:00+08:00
---
- **GitHub Actions 的 `uses:` 一律釘 commit SHA，`actions/*`、`github/*` 也一樣（ci；[#4327](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4327)）**：tag 可以被上游改指，先前只有第三方 action 釘 SHA。現在 244 處第一方引用（12 個 action）改成 `@<40 位 SHA> # vX.Y.Z`，SHA 取該 tag 目前指向的 commit，執行的程式不變。zizmor 打開 `unpinned-uses`（預設政策：全部 hash-pin），pre-commit 與 CI 會擋下任何未釘 SHA 的 `uses:`；Renovate 對整個 github-actions manager 維持釘版，同時更新 SHA 與版本註解，不再有第三方清單要同步。
