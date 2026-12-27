---
section: Changed
topic: portal
issues: [4404]
breaking: false
created: 2026-12-02T18:30:00+00:00
---
- **⚠️ breaking：hex 色碼、inline style 的 px、飽和 error／warning token 當文字色，改由 ESLint 規則加每檔計數 ratchet 管（[#4404](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4404)）**：`da/no-hardcoded-hex`、`da/no-hardcoded-px`、`da/no-saturated-text-token` 取代 `check_design_token_usage.py` 與 `design-token-usage` hook（已刪除），舊版字串裡出現 `/*` 時會略過後面的程式碼。範圍與色票規則相同，既有的記在 `eslint-suppressions.json`，每條規則各自不得上升。`/* token-exempt */` 不再有作用，改用 `// eslint-disable-next-line da/<規則> -- <理由>`；新增豁免時跑 `make eslint-suppressions` 把它記進 `tools/portal/eslint-directive-baseline.json`。檢查改名為 `make lint-portal-eslint`、`make eslint-suppressions`、hook `portal-eslint`／`eslint-suppressions-diff`、`check_eslint_suppressions.py`。
