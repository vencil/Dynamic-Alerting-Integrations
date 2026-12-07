---
section: Fixed
topic: da-tools
issues: [4636]
created: 2026-12-07T03:43:18+00:00
---
- **一次寫多個檔、只准整檔替換的工具，遇到 sticky 目錄裡別人的檔，改為一個都不寫就先拒絕（da-tools；[#4636](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4636)）**：sticky 目錄（如 `/tmp`）只准檔的擁有者、目錄的擁有者或 root 改名蓋過檔案；檔與目錄都看似可寫時，預檢先前照樣放行，寫到那個檔才以 `Operation not permitted` 失敗，前面的檔已經寫入、不會還原。現在預檢就拒絕，所有檔維持原樣。涵蓋一次寫多個檔的 `state-reconcile` 與 `configmap-assemble --split-dir`（只寫一個檔的工具本來就不會寫一半，行為不變）。root 照舊放行（user namespace 裡的 root 對沒有映射的檔其實改不了，與先前相同、寫到時才失敗）；非 root 但持有 `CAP_FOWNER` 的行程會被誤擋。結束碼不變。
