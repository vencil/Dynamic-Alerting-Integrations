---
section: Removed
topic: da-tools
issues: []
breaking: true
created: 2026-12-27T12:00:00+08:00
---
- **`da-tools validate-config` 移除 `--version-check`**：它比對的是本 repo 文件裡的版號，在映像裡從來沒有東西可比。指令帶著這個旗標會以 exit 2 結束，把旗標拿掉即可；其餘檢查與結束碼不變。
