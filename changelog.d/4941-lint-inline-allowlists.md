---
section: Changed
topic: ci
issues: [4941]
created: 2026-12-18T00:13:30+00:00
---
- **lint 檔內的例外清單併入 `lint-exemptions.toml` 或改為可對帳的範圍規則（lint；[#4941](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4941)）**：codename-leak 的 `PER_FILE_ALLOWLIST` 改名 `CODENAME_SUBJECT_FILES`、每筆附理由、須是 tracked 檔；codename-gate 刪掉自己那份 glossary 清單，只讀第一層給的檔。doc-map 檢查刪掉三個已被 `docs/internal/` 目錄排除蓋掉的檔名，並由測試要求每個檔名都排除到目錄規則以外的 tracked 檔。chart-pull-surface 不再讀 tracked symlink（`docs/CHANGELOG.md` 原本把已排除的 `CHANGELOG.md` 讀回來）。⚠️ breaking：`check_unpinned_deps.py` 刪掉檔內的 `BASELINE_ALLOWLIST`，兩筆例外改寫成豁免檔裡 `lint = "unpinned-deps"` 的條目；條目只在該行真有未釘版的安裝時才算用到，沒用到的條目讓 `--ci` 回 1（這支 lint 原本沒有過期檢查）。
