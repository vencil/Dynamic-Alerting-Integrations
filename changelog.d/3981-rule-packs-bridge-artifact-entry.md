---
section: Fixed
topic: docs
issues: [3981]
created: 2026-12-03T16:32:46+00:00
---
- **mkdocs 的 rule-pack 頁面橋接改經寫入入口，舊的 `docs/rule-packs` symlink 不再讓建站失敗（[#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)）**：`docs/rule-packs` 還是舊版留下的 `-> ../rule-packs` symlink 時，原本整個建站以 `SameFileError` 結束；Windows checkout 把它變成的小檔案則是 `FileExistsError`。這兩種現在都當成橋接自己的過期輸出：只移除連結或檔案本身，連結指向的 `rule-packs/` 不會被動到，再照常建出複本。複本經 `write_repo_artifacts` 寫出，內容與來源逐位元組相同，權限一律 0644（原本會照抄來源的權限），修改時間沿用來源的，`mkdocs build --dirty` 照舊只重建來源有變的頁面。目錄建不出來時是點名路徑的 `OutputWriteError`。
