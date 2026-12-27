---
section: Changed
topic: ci
issues: [4941]
breaking: false
created: 2026-12-18T00:13:30+00:00
---
- **lint 檔內的例外清單併入 `lint-exemptions.toml` 或改為可對帳的範圍規則（lint；[#4941](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4941)）**：codename-leak 的 `PER_FILE_ALLOWLIST` 改名 `CODENAME_SUBJECT_FILES`、每筆附理由；codename-gate 刪掉自己的 glossary 清單；doc-map 刪掉三個已被目錄排除蓋掉的檔名；chart-pull-surface 不再讀 tracked symlink。⚠️ breaking：以下改寫成豁免檔條目，沒用到的條目讓 `--ci` 回 1——`check_unpinned_deps.py` 的 `BASELINE_ALLOWLIST`；`check_makefile_targets.py` 的 `_EXEMPT`、`check_threshold_reachability.py` 的 `_DEFAULTS_WRITER_EXEMPT`、`check_lint_toolchain_fit.py` 的 `ALLOWLIST`（整檔條目，已不命中的五筆沒搬）；`check_datools_version_literals.py` 的 `ALLOWLIST`（逐處一筆，同一行兩次出現不能豁免，生成檔改為範圍規則）；`check_changelog_tag_parity.py` 的 `UNTAGGED_HEADINGS`；`cross_ns_url_lint.config.yaml` 的 `exemptions`（該鍵與 `exit_condition` 必填檢查移除，退場條件改由 `tracking` 指向的票承擔，config 留著該鍵會 rc 2）。iac-helm 的 `EXEMPTIONS` 沒被用到（該 chart 每個 render 都跑完）或指名已不存在的 chart 時改為 BLOCK。
