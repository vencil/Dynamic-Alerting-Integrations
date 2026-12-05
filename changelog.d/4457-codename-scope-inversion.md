---
section: Changed
topic: lint
issues: [4457, 4465]
created: 2026-12-05T12:21:00+00:00
---
- **代號 lint 的 Markdown 範圍改為預設全掃、只列例外類別（lint；[#4457](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4457)、[#4465](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4465)）**：`check_codename_leak.py` 與 `check_codename_gate.py` 不再用手寫的檔案清單，而是掃 repo 內所有受追蹤的 `.md`（含 `.en.md`），只排除附理由的內部類別（`docs/internal/**`、`changelog.d/`、`CHANGELOG*.md`、agent 指示檔、`tests/`、`third_party` 等）；新增的 md 自動進範圍，helm chart README、`SECURITY.md`、`try-local/README.md`、`tools/portal/README.md` 等因此開始受檢。portal 執行時用 `fetchPageData('…')` 讀的 `docs/assets/*.json` 也納入掃描，清單由原始碼推出，讀不出檔名的呼叫一律結束碼 2。
