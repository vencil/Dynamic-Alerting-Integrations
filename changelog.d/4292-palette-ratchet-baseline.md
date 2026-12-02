---
section: Changed
topic: portal
issues: [4292, 4435]
created: 2026-11-29T02:31:00+00:00
---
- **⚠️ breaking：Tailwind 色票改由 ESLint 規則 `da/no-tailwind-palette` 以每檔計數 ratchet 管，`gray-*`／`white`／`black` 也擋（[#4292](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4292)）**：取代 `design-token-usage` 的 `slate-*` 檢查。名單在 `tools/portal/eslint-rules/palette-rule.json`（22 個預設色系加 `white`／`black`），範圍是 `tools/portal/` 底下所有 JS 系的檔（排除 `node_modules/`、`tests/`）；既有的量記在 ESLint bulk suppressions `tools/portal/eslint-suppressions.json`，`eslint-suppressions-diff` 擋任一檔對 diff base 上升。檢查跑 `make lint-portal-eslint`，遷掉後跑 `make eslint-suppressions`；需要 `make portal-deps`。豁免只接受 `// eslint-disable-next-line da/no-tailwind-palette -- <理由>`，被壓住的色票數上升或出現新理由時也擋，PR 描述寫 `bypass-lint: palette-exemption` 加 `reason:` 行可放行（[#4435](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4435)）；`slate-900`／`slate-100` 與 `token-exempt` 不再豁免色票。`scan_component_health.py` 的 `tailwind_palette` 改讀 suppressions。另補 `--da-color-success-text`、`--da-color-info-text`。
