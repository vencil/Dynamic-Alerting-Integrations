---
section: Changed
topic: ci
issues: [4941]
created: 2026-12-18T00:13:30+00:00
---
- **lint 檔內的例外清單併入 `lint-exemptions.toml` 或改為可對帳的範圍規則（lint；[#4941](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4941)）**：codename-leak 的 `PER_FILE_ALLOWLIST` 改名 `CODENAME_SUBJECT_FILES`、每筆附理由、須是 tracked 檔；codename-gate 刪掉自己那份 glossary 清單。doc-map 檢查刪掉三個已被目錄排除蓋掉的檔名。chart-pull-surface 不再讀 tracked symlink。⚠️ breaking：`check_unpinned_deps.py` 的 `BASELINE_ALLOWLIST` 改寫成豁免檔的 `unpinned-deps` 條目，只在該行真有未釘版安裝時才算用到，沒用到的讓 `--ci` 回 1。⚠️ breaking：`check_makefile_targets.py` 的 `_EXEMPT`、`check_threshold_reachability.py` 的 `_DEFAULTS_WRITER_EXEMPT`、`check_lint_toolchain_fit.py` 的 `ALLOWLIST` 改寫成不帶 `match` 的整檔條目，各自的過期自檢改由共用的 `unmatched` 判定；toolchain-fit 偵測不再命中的條目也算過期，已不命中的五筆沒有搬過去。⚠️ breaking：`check_datools_version_literals.py` 的 `ALLOWLIST`（檔案＋版本＋次數）改成逐處一筆、以所在原始碼行為 `match` 的條目；同一行兩次出現不能豁免；生成檔改為範圍規則。iac-helm 的 `EXEMPTIONS` 沒被任何 finding 用到（該 chart 每個 render 都跑完）或指名已不存在的 chart 時改為 BLOCK。
