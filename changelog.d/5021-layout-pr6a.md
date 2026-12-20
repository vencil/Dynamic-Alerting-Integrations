---
section: Changed
topic: dx
issues: [5021]
created: 2026-12-20T14:50:07+00:00
---
- **Makefile 的讀者改走一個共用讀取器，為拆成 `make/*.mk` 做準備（dx；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：新增 `scripts/tools/_lib_makefile.py`，以 `make --print-data-base` 回答 make 讀了哪些檔（含 `include`）、這些檔的文字與逐行位置，以及規則資料庫（target、prerequisite、未展開的 recipe、變數）；不執行任何 recipe（萬用規則 `%:` 不會被拿去做讀取用的目標；make 一定會重做的「產生被讀 makefile 的規則」與 `.DEFAULT` 由測試擋在 repo 外），沒有 `make` 時報錯而不是回空。原本自己開根目錄 `Makefile` 的 lint（`makefile-targets-check`、`chart-ship-surface`、`orphan-lint-check`、`unpinned-deps-check`）與測試全改用它，新守衛擋再出現直接讀 `Makefile` 的程式；其中 `makefile-targets-check`、`chart-ship-surface`、`unpinned-deps-check` 的 pre-commit hook 在 `make/*.mk` 或讀取器改動時也會跑。`chart-ship-surface` 解析 `$(CHART_DIR)` 改用 make 最終的變數值（`include` 順序、`override` 都算數），不再取合併文字裡最後一次賦值。Makefile recipe 路徑檢查補上 `bash -c '…$$(…)…'` 單引號內的命令替換。
