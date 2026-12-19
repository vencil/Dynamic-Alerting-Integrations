---
section: Changed
topic: ci
issues: [4999]
created: 2026-12-19T11:13:09+00:00
---
- **每個 CI job 都有逾時上限（ci；[#4999](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4999)）**：原本沒設 job 層級 `timeout-minutes` 的 job 一律補上整數上限（卡住的 job 不再沿用 GitHub 預設的 6 小時），Federation E2E 放寬到容得下最慢的那次成功 run，forge-e2e-github 的上限調到高於內層 `go test -timeout`，其餘低於公式值的既有上限一律提高到公式值（公式是全部 job 的下限）。新守衛 `tests/ops/test_workflow_job_timeouts.py` 要求每個 job 都有正整數字面值上限，上限不低於公式最小值，且 job 內的預算與各種逾時（含 `ci_flake_retry.py` 的預設值）都小於上限、不是字面值就擋；上限合不合理改由 `make workflow-timeouts` 依 Actions 最近成功 run 的 p95 與公式報告，不在 repo 裡存快照。
