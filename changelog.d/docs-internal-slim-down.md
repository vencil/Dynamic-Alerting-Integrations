---
section: Changed
topic: docs
issues: []
created: 2026-12-25T19:00:00+00:00
---
- **內部文件重新整理（docs）**：`docs/internal/` 刪掉已完成的計畫、一次性量測資料與過期的複本；留下的手冊改成依「要做什麼」查找，告警 runbook 開頭有「告警 → 處置」表，清單類內容改指向設定檔或由程式產生。提交訊息的 type／scope 只以 `.commitlintrc.yaml` 為準，`check_commit_scope_doc.py` 隨之移除。`federation-proxy` chart 0.2.3 與 `vector` chart 0.17.3 只改註解；`vector` 的註解在 ConfigMap 裡，升級時會看到一次設定變更。
