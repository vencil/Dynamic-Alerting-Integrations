---
section: Changed
topic: ci
issues: [4941]
created: 2026-12-18T00:13:30+00:00
---
- **lint 檔內的檔案排除清單改為可對帳的範圍規則（lint；[#4941](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4941)）**：codename-leak 的 `PER_FILE_ALLOWLIST` 改名 `CODENAME_SUBJECT_FILES`、每筆附理由、須是 tracked 檔；codename-gate 刪掉自己那份 glossary 清單，只讀第一層給的檔。doc-map 檢查刪掉三個已被 `docs/internal/` 目錄排除蓋掉的檔名，並由測試要求每個檔名都排除到目錄規則以外的 tracked 檔。chart-pull-surface 不再讀 tracked symlink（`docs/CHANGELOG.md` 原本把已排除的 `CHANGELOG.md` 讀回來）。
