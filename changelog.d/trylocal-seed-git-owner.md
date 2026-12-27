---
section: Fixed
topic: docs
issues: []
created: 2026-12-27T15:22:11+00:00
---
- **在 Linux 與 WSL2 上用一般使用者看 try-local 產生的 commit，不再被 git 拒絕**：`try-local/seed/conf.d/.git` 由容器的 root 建立，README 的 `git -C try-local/seed/conf.d log` 會報 `dubious ownership`。現在啟動時把它改成跟目錄相同的擁有者；已經有這個目錄的人重新啟動一次就會修正。
