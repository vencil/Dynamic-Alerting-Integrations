---
section: Fixed
topic: ci
issues: [3981]
created: 2026-12-03T16:23:12+00:00
---
- **`analyze_bench_history --cache-dir` 的寫入改經 `_lib_output`，快取讀不了的檔改為略過並點名（[#3981](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3981)）**：`--cache-dir` 不能當目錄時（上層是檔案等），原本是 traceback 加 `unexpected internal error`，現在是一行並點名 `--cache-dir`（rc 2），而且在呼叫 `gh` 之前就擋下。快取裡某個 run 的目錄被同名檔案佔住、或下載完成標記寫不進去時，該 run 會略過或降級為未快取，並印出原因；原本是 internal error。快取的 `bench-baseline.txt` 是 FIFO 時原本會卡住，不是 UTF-8 時原本是 internal error，現在都略過該 run 並點名該檔。可讀的快取得到的輸出不變。
