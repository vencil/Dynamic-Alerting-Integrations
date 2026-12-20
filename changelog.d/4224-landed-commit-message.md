---
section: Added
topic: ci
issues: [4224, 4930]
created: 2026-12-02T04:00:00+00:00
---
- **合併的訊息改由腳本組出並驗過，main 上再驗一次（[#4224](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4224)）**：PR 的 `commitlint` 只讀標題與 commit，進 main 的 squash 訊息卻是合併時才寫的，可以被整個換掉（#4333 進 main 時就少了它的 commit 都帶著的 `Self-Review-Pass-2`）。新增 `make squash-merge PR=<N> [MERGE=1]`（`scripts/tools/dx/squash_merge.py`）作為合併的唯一路徑：以 `<標題> (#N)`、各 commit 內文、全部 commit 的 trailer 合成單一 block 組出訊息，用同一支引擎驗過，只在 `mergeable_state` 為 `clean` 時釘 head sha 合併，PR 落後 main 且兩邊自分岔起改到同一個檔時拒絕、要先更新分支讓 CI 重跑（[#4930](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4930)）；預設只印不合。另新增 `Landed commit message` workflow，每次 push 到 main 用同一支引擎驗新進的那一個 commit（一次 push 多於一個 commit 即失敗：main 只收 squash），失敗時為那個 commit 開一張票，下一次 push 轉綠也不會自動關閉（[#5052](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5052)）——它只偵測繞過腳本的合併，不能阻止。
