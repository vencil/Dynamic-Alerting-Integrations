---
section: Changed
topic: dx
issues: [4570]
created: 2026-12-13T16:52:54+00:00
---
- **`validate_all.py --smart` / `--watch` 改用各檢查在 `.pre-commit-config.yaml` 宣告的輸入選檢查（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：檢查由跑它的 hook 的 `files:` / `exclude:` 選中，不再讀另外手寫的路徑表；原表缺 `scripts/ops/`，改那裡的 wrapper 時 `--watch` 不會重跑讀它的檢查。`--watch` 改為監看 git 列出的全部檔案（不在 repo 裡就 exit 2）。沒有 hook 的檢查（mermaid、rule_packs、cli_default_drift、frontmatter_versions）沒有宣告輸入，任何變更都會選到。連同 `head-blob-hygiene`（`always_run`），任何變更至少會跑這 5 支；只有讀不到那份設定時才是「影響未知、全部跑」。`doc-links-check`、`alert-reference-check`、`tool-map-check` 的 `files:` 補上檢查實際會讀的檔（根目錄 README／CHANGELOG／CLAUDE.md、`rule-packs/*.md`、兩份 ALERT-REFERENCE、tool-map），pre-commit 改這些檔時也會跑。
