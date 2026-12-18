---
section: Changed
topic: ci
issues: [4939]
created: 2026-12-18T04:51:06+00:00
---
- **直接回報的必要檢查（`kind: job`）同樣不得在步驟裡吞掉結束碼（ci；[#4939](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4939)）**：#4937 對 gate 決策路徑立的步驟規則，現在也套到 `.github/required-checks.yaml` 裡每個 `kind: job` 必要檢查：步驟層不得有 `continue-on-error` 鍵（寫 `false` 也擋）；`|| true`、`|| :`、`set +e`、`set +o errexit` 一律不得出現；`shell:` 只收未指定、`bash` 或 `sh`；本地 composite action 的步驟一併檢查。job 層的 `continue-on-error` 也改成看有沒有這個鍵。規則抽到 `tests/ops/_step_exit_rules.py`，兩支守衛共用。⚠️ 行為變更：(1) 刪除「下一個指令是 `exit 1`～`exit 255` 就放行」的例外——errexit 下它只改變回報的非零碼，判斷它卻要一個 bash 剖析器，審查一再找到放行錯的寫法；要在失敗前印診斷，直接寫 `cat log >&2` 再 `exit 1`，repo 內四處已照此改寫。(2) 改讀原始腳本（另讀一份去掉反斜線續行的版本），不再先剝註解，所以寫在註解或字串裡也會被擋；換來的是任何註解或引號的誤判都藏不住真正的 `set +e`。違反時 `test_required_checks_ssot.py` 點名 job、步驟與行。
