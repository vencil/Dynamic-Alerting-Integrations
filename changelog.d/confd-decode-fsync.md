---
section: Changed
topic: exporter
issues: []
created: 2026-12-12T07:50:00+00:00
---
- **`da-guard confd-decode` 寫出的每個檔案改為 fsync 後再 rename，並 fsync 目錄（exporter）**：三份原子寫入 helper 合成一份後，confd-decode 與 confd-split、write 子命令採同一套寫法。過去 confd-decode 不 fsync，斷電後可能留下空檔或舊檔；現在寫出的樹在 rename 前已落盤。影響：解碼大量 key 時每個檔案多兩次 fsync；在拒絕對一般檔案 fsync 的檔案系統上，confd-decode 會以錯誤結束（目錄 fsync 失敗仍只是略過）。
