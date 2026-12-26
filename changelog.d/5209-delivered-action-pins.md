---
section: Changed
topic: da-tools
issues: [5209]
created: 2026-12-26T08:00:00+08:00
---
- **`da-tools init` 寫給客戶的 GitHub Actions 版號只有一個來源，第三方 action 改釘 commit SHA（da-tools、portal；[#5209](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5209)）**：產生的 workflow 裡 `marocchino/sticky-pull-request-comment` 由 `@v2` 改為 `@<commit SHA> # v2.9.4`，上游改指 tag 時不會換掉你 PR 上執行的程式；`actions/checkout` 與 `azure/setup-helm` 維持大版號 tag。portal 的 CI/CD 設定精靈改為顯示由 `da-tools init` 直接產生的內容，不再另存一份範本，兩邊的 action、helm、chart 與 da-tools 版號不會不同。⚠️ 已產生的專案不會自動更新，要跟進請自行修改 workflow 裡的 `uses:` 那一行。
