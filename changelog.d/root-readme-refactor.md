---
section: Changed
topic: docs
issues: []
created: 2026-12-26T16:20:00+00:00
---
- **根 README 改成依角色與階段導引的首頁（docs）**：開頭一張表，把決策者、平台工程師、領域專家與租戶在評估、導入、日常使用三個階段各自帶到該看的一頁；目錄結構表移除，元件說明以各目錄的 README 為準。覆蓋率徽章改由 `pyproject.toml` 的 `fail_under` 推導，`make sync-counts` 寫回；README 不再寫 Python 工具數量。`rule-packs/README.md` 的 4 個連結在 GitHub 上原本打不開，已改成 repo 內路徑，文件站建置時自動換成站上的路徑。
