---
section: Fixed
topic: da-tools
issues: []
created: 2026-12-12T11:26:23+00:00
---
- **`config-history` 的 `size` 改為位元組數（da-tools）**：`snapshot` 記錄、`show` 以 `(N bytes)` 印出的 `size` 先前是解碼後的字元數，含中文或其他非 ASCII 字元的檔會少算；現在是檔案在磁碟上的位元組數。之前的快照保留當時記下的值。
