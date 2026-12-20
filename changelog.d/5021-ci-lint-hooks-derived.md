---
section: Changed
topic: ci
issues: [5021]
created: 2026-12-19T16:00:01+00:00
---
- **CI Lint job 的 hook 清單改由設定導出（ci；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：不再逐行列出 87 個 hook；凡未記在 `tests/lint/precommit-ci-ledger.yaml` 的 auto／manual hook 都由 `scripts/ops/ci_lint_hooks.py` 逐一執行、一個紅不擋其餘、全部跑完才判定，新 hook 預設就進 CI。python 與 node 基底映像升到與 golang、alpine 相同的 Alpine 3.25（nginx 上游尚無 alpine3.25 版本，列為明示的落後例外，有守衛）。兩支排程 workflow 開失敗 issue 改用共用的 `scripts/ops/file_failure_issue.py`。
