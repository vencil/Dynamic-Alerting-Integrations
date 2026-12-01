---
section: Fixed
topic: ci
issues: [4294]
created: 2026-11-29T02:30:00+00:00
---
- **CHANGELOG 的版本段落與 git tag 由 lint 對帳（ci；[#4294](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4294)）**：新增 `changelog-tag-parity`，`CHANGELOG.md` 每個 `## [vX.Y.Z]` 段落都要有同名的平台 tag，主檔範圍內的每個正式版 tag 也都要有段落（pre-release tag 不算；最新一段在 tag 推上前可先寫）。「有 tag 沒段落」只在改到 CHANGELOG.md 時擋，其餘只發 warning，從 release 分支推的 hotfix tag 不會讓無關的 PR 轉紅；`vibe-release` 寫明 hotfix 後要把段落帶回 main。沒有 tag 的 checkout 以結束碼 2 結束，不當成通過；CI 在有完整 tag 的 Lint job 跑。補上缺漏的 `v2.9.1` 段落（原樣取自 `v2.9.1` tag 裡的 CHANGELOG）。v2.0.0 段落的版號說明原本寫「v2.0.0-preview 系列無 Git tag，統一於 v2.6.0 正式釋出」，兩處都不對（preview 有三個 tag；「v2.6.0」是歷次版號批次替換改出來的），改為只寫 git 查不到的事：v1.12.0／v1.13.0 是開發期間的內部版號，變更收在 v2.0.0。
