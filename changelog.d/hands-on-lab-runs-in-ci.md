---
section: Changed
topic: docs
issues: []
created: 2026-12-27T06:12:50+00:00
---
- **動手實驗的輸出改由測試實跑產生**：頁面縮短為 8 步，五個租戶的範例設定抽成 `tests/fixtures/hands-on-lab/conf.d/`，一行指令就能下載；`tests/dx/test_hands_on_lab.py` 依頁面順序執行每個命令，輸出與頁面不同就失敗。
