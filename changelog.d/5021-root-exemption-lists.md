---
section: Changed
topic: lint
issues: [5021]
created: 2026-12-19T16:12:16+00:00
---
- **根目錄例外清單收斂（lint；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：⚠️ `.doclinkignore`、`.docorphan-ignore` 刪除，例外改寫進 `lint-exemptions.toml`（lint 名 `doc-links`、`orphan-docs`，沒用到的條目紅）；`rule-packs/` 下由 mkdocs 搬進站內的頁面改從站上位置解析連結，孤兒檢查的類別排除與指向他檔的 symlink 改成碼內規則，連到自己的頁面不再算有人連。`.changelog-lint-ignore` 清空，條目不在 `<最新 tag>..HEAD` 或解析不到時 `changelog-lint` 紅。`.sed-damage-allowlist` 刪除：合法縮檔改在那次 commit 設 `SED_DAMAGE_ALLOW_SHRINK=<path>[,<path>]`，只放行截斷檢查，NUL 檢查照跑。pre-commit 帳本測試另擋「呼叫 manual hook 卻沒帶 `--hook-stage manual`」。
