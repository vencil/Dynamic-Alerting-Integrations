---
section: Removed
topic: docs
issues: []
breaking: false
created: 2026-12-28T09:00:00+08:00
---
- **文件與工具不再帶平台版號**：文件、portal 頁面與測試套件各自寫一份平台版號，每次發版都要整批改寫，而它不對應任何可安裝的東西。文件、portal 頁面、JSON Schema 與 e2e 套件裡的版號欄位全部刪除，frontmatter 再出現 `version:` 會被 `version-consistency` 擋下；README 的版號徽章改讀 GitHub 上最新的 Release。工具這邊移除 `mkdocs.yml` 的 `platform_version`／`exporter_version`／`tools_version`、`check_frontmatter_versions.py` 與產生器寫進文件的 `version:`。Playbook 的「多久沒對照現況」改用日期：`verified-at: YYYY-MM-DD`，超過 180 天由 `make playbook-freshness` 提醒；`make playbook-freshness-ll` 移除。只影響本 repo 的開發者。
