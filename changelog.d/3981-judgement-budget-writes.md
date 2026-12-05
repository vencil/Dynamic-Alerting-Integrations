---
section: Fixed
topic: ci
issues: [3981]
created: 2026-12-05T14:30:00+00:00
---
- **`measure_judgement_budget` 的寫入改經 `_lib_output`，`--tree` 不再複製（[#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)）**：`--tree` 改由 git 就地讀取（`--work-tree`），寫入選自該 commit 的 checkout。原本先 `copytree`，樹裡有 FIFO 時是 `shutil.Error` internal error，現在 git 略過它照常量測。樹裡有帶 commit 的巢狀 git repo 時改為 rc 2 並點名路徑：git 只記成 gitlink，判定讀不到其下的檔。`--work-dir` 建不了（上層是檔案等）、或 `result.json` 寫不了時，原本是 traceback，現在是一行並點名 `--work-dir`（rc 2）。job 目錄建不了、暫存目錄建不了、暫存檔寫不了，都改為 rc 2 並點名；判定子行程寫不了報告時以 rc 2 結束，不再 traceback。git 被 signal 終止時訊息說明是哪個子指令、怎麼結束的。`--work-dir` 照舊保留並寫入 `result.json`。
