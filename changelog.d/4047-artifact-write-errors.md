---
section: Fixed
topic: da-tools
issues: [4047, 4072]
breaking: true
created: 2026-12-10T10:00:00+08:00
---
- **⚠️ 生成物寫入與 `config-history snapshot` 不再寫出壞產物（[#4047](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4047)、[#4072](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4072)）**：原子取代的生成物（`state-reconcile --manifest-path`、`generate-routes -o` 等）結尾帶 `/` 的路徑是結束碼 `2`（以前寫出去掉斜線的檔、結束碼 `0`）；只准原子取代的寫入遇到 FIFO、裝置等非一般檔時結束碼 `2`，不再就地寫入；失敗訊息帶實際的 errno，不再一律是 `1`。`config-history snapshot` 要用的 `snap-<id>/` 留有上一次失敗寫下、而這次快照不會寫的檔時結束碼 `2` 並點名該目錄，不再沿用它、把舊檔混進新快照。
