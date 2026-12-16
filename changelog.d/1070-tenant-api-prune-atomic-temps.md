---
section: Fixed
topic: tenant-api
issues: [1070]
created: 2026-12-16T17:09:05+00:00
---
- **tenant-api 啟動時清掉寫到一半被殺留下的暫存檔（[#1070](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1070)）**：寫 conf.d 用「暫存檔＋改名」，程序在改名前被 SIGKILL／OOMKilled 時，`<檔名>.<亂數>.tmp` 會留在原地；conf.d 放在 PVC 上時（chart 建議的生產設定）重啟也不會清。現在啟動時、開始服務前，會刪掉服務 worktree 裡（含 conf.d 旁的 split 分片目錄）與 git dir 裡 publish marker 的這類暫存檔。只刪名稱完全符合、git 沒有追蹤的一般檔案；git 答不出追蹤狀態時一個都不刪。
