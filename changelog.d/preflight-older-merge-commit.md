---
section: Fixed
topic: ci
issues: []
created: 2026-12-25T11:33:53+00:00
---
- **commit 標題檢查不再誤擋較舊的合併 commit（ci）**：合併 commit 後面還有其他 commit 時，`make pr-preflight` 與 CI 會把它當成格式錯誤。現在不論位置都會略過。
