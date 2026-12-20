---
section: Changed
topic: ci
issues: [5052]
created: 2026-12-20T21:22:12+08:00
---
- **排程 workflow 失敗一律開追蹤 issue（ci；[#5052](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5052)）**：新增 composite action `.github/actions/report-scheduled-failure`，以 `scripts/ops/file_failure_issue.py` 為唯一回報器（同標題前綴的開著票只留言；`streak` 選項連續失敗 N 次才開，`priority` 選項定新票優先級），自己抓取腳本與它 import 的兩個函式庫。19 支排程 workflow 中 15 支由只拿 `issues: write` 的獨立 job 回報（含原本完全沒有回報的 11 支），try-local smoke 的自製 streak 與 required-checks-drift 的自製開票邏輯改用它；有自己開票器的 4 支登錄於 `lint-exemptions.toml`。新 lint `scheduled-failure-report-check` 擋下沒有回報也沒有登錄理由的排程 workflow，以及登錄卻其實有回報的過期條目。
