---
section: Fixed
topic: ci
issues: [3981]
created: 2026-12-03T16:23:12+00:00
---
- **`analyze_bench_history --cache-dir` 的寫入改經 `_lib_output`，快取讀不了的檔改為略過並點名（[#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)）**：`--cache-dir` 不能當目錄時（上層是檔案等），原本是 traceback 加 `unexpected internal error`，現在是一行並點名 `--cache-dir`（rc 2），而且在呼叫 `gh` 之前就擋下。快取裡某個 run 的目錄被同名檔案佔住時，原本是 internal error，現在略過該 run 並印出原因。快取命中改為「下載完成標記是一般檔」：標記的位置是目錄、或 run 目錄沒有權限讀時，原本前者算命中、後者是 internal error，現在都當未命中重新下載。快取的 `bench-baseline.txt` 是 FIFO 時原本會卡住，不是 UTF-8 時原本是 internal error，現在都略過該 run 並點名該檔。`--ci` 改為套用文件既有的「成功 run 數」門檻：可讀的 run 少於 `min(26, N)` 時是 rc 2（資料不足），原本只在報表標 ❌、仍回 0。可讀的快取得到的輸出不變。
