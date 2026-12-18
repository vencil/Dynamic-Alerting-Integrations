---
section: Changed
topic: ci
issues: [4939]
created: 2026-12-18T04:51:06+00:00
---
- **直接回報的必要檢查（`kind: job`）同樣不得在步驟裡吞掉結束碼（ci；[#4939](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4939)）**：#4937 對 gate 決策路徑立的步驟規則，現在也套到 `.github/required-checks.yaml` 裡每個 `kind: job` 必要檢查（例如 `Lint`、`Portal Tests`、`Smoke Tests (Chromium)`）：步驟層不得有 `continue-on-error` 鍵（寫 `false` 也擋）；`|| true`、`|| :`、`set +e`、`set +o errexit` 只在下一個指令是 `exit 1`～`exit 255` 時放行；`shell:` 只收未指定、`bash` 或 `sh`；本地 composite action 的步驟一併檢查。job 層的 `continue-on-error` 也改成看有沒有這個鍵：原本寫 `off` 或 `false` 會被放行。規則抽到 `tests/ops/_step_exit_rules.py`，兩支守衛共用一份；同時補上三種原本放行的寫法：反斜線續行拆開的 `set \` ＋換行＋`+e`、被 pipe 的 `{ …; exit 1; } | tee` 裡的 `exit`（只結束子程序），以及跨行的引號字串裡被當成註解吃掉的指令。違反時 `test_required_checks_ssot.py` 點名 job、步驟與行。
