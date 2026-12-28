---
section: Removed
topic: ci
issues: []
breaking: false
created: 2026-12-27T12:00:00+08:00
---
- **移除改寫版號的工具與打 tag 前的檢查**：版號改由發布時蓋上，`bump_docs.py`、`make bump-docs`、`make version-show`、`make pre-tag`、`make changelog-release-date` 都沒有用處了。文件裡的計數改由 `sync_counts.py` 維護（`make sync-counts` 寫回、`make version-check` 檢查）。資安公告檢查、自建映像掃描與發布驗證保留為獨立的 make 目標。只影響本 repo 的開發者。
