---
section: Changed
topic: ci
issues: [4224]
breaking: false
created: 2026-12-02T03:00:00+00:00
---
- **⚠️ breaking：commit 訊息規則只剩一個引擎，PR 只驗標題（[#4224](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4224)）**：必要檢查 `commitlint` 不再跑 Node commitlint，改跑 `scripts/tools/dx/pr_preflight.py`，也就是本地 commit-msg hook 原本就用的那一支。兩套引擎原本對同一批訊息判定不一致。現在：
  - 長度只有一條規則：header 不超過 100 字，PR 標題連同 ` (#N)` 一起算；內文與 trailer 行不限長。
  - `.commitlintrc.yaml` 只放 `type-enum` 與 `scope-enum` 兩份資料，其餘規則都在 `pr_preflight.py`。
  - CI 只驗 PR 標題，也就是 squash 後在 main 上的標題；分支上各 commit 的標題只由本地 hook 檢查。
  - `Self-Review-Pass-2` trailer 不再要求：`self-review-pass2.yaml` 與 `--check-pass2-trailer-strict` 刪除，自審結果寫在 PR 說明。preflight 的 `Commit scope` 一併刪除。
  - `--pr-title-max-length` 移除，`--check-pr-title` 改以 `--pr` 的號碼算長度。
  - `planning-status-sync` 依 ADR-501 維持 soft-warn，補登記到 `.github/required-checks.yaml` 的 advisory。
  - 守衛：`tests/ops/test_commit_message_engine.py`。
