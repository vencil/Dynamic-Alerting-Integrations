---
section: Removed
topic: docs
issues: []
breaking: false
created: 2026-12-28T09:00:00+08:00
---
- **工具不再讀寫平台版號**：文件、portal 頁面與測試套件各自寫一份平台版號，每次發版都要整批改寫，而它不對應任何可安裝的東西。移除 `mkdocs.yml` 的 `platform_version`／`exporter_version`／`tools_version`、`check_frontmatter_versions.py` 與產生器寫進文件的 `version:`。Playbook 的「多久沒對照現況」改用日期：`verified-at: YYYY-MM-DD`，超過 180 天由 `make playbook-freshness` 提醒；`make playbook-freshness-ll` 移除。只影響本 repo 的開發者。
