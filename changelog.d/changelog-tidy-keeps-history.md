---
section: Fixed
topic: release
issues: []
breaking: false
created: 2027-01-01T06:20:40+00:00
---
- **`make changelog-tidy` 不再截短本機的 git 歷史（release）**：它抓發版的 tag 時只取一層，完整的 clone 跑完會變成淺的，之後需要歷史的檢查會失敗。現在本機已有那個 commit 就不抓，完整的 clone 也不再只取一層。已經變淺的 clone 用 `git fetch --unshallow origin` 復原。
