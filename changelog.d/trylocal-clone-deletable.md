---
section: Fixed
topic: try-local
issues: []
breaking: false
created: 2027-01-01T23:20:00+08:00
---
- **try-local 存檔後，clone 下來的目錄刪得掉了（dx）**：在 Tenant Manager 存過檔後，`try-local/seed/conf.d/.git` 裡有些目錄只有容器的使用者能寫，在 Linux 或 WSL2 上刪除整個 clone 會出現 `Permission denied`。現在一般使用者可以直接刪。README 另外說明：Docker 直接裝在 WSL2 裡時，試用期間要開著 WSL2 的終端機，否則 WSL2 會停止，網頁就連不上。已經有這種目錄的舊 clone，要用 `sudo rm -rf` 刪。
