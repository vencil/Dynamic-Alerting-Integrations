---
section: Fixed
topic: tools
issues: [4250]
created: 2026-12-01T22:01:09+00:00
---
- **最後兩支逐檔寫入的工具改為整批，並加守衛擋住迴圈裡逐檔改寫（[#4250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4250) 最後一批）**：`gen_am_duration_json` 改經 `write_repo_artifacts`，`WROTE:` 行改在寫完後印。`state_reconcile` 先讀完並遷移每個 state 檔、判斷每個 state 檔與 manifest 都寫得進去，才寫第一個：之後的 state 檔讀不到或唯讀、manifest 寫不進去時，前面的 state 檔不再先被遷移（manifest 仍以 `--manifest-path` 被指名）。`write_repo_artifacts` 新增 `atomic_only`，一併判斷既有檔所在目錄放得下替換用的暫存檔。新守衛 `tests/shared/test_artifact_writes_are_batched.py` 以 AST 擋下在迴圈或 comprehension 裡呼叫 `write_repo_artifact`（直接或經同模組函式）、以及把它當值傳遞、改名匯入、以字串取用；例外列在 `ALLOWED`（一條一行理由，過期條目也紅）。寫哪些檔、`flag` 與權限位都不變。
