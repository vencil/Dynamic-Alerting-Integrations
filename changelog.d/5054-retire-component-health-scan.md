---
section: Removed
topic: dx
issues: [5054]
breaking: false
created: 2026-12-22T19:13:21+00:00
---
- **⚠️ breaking：移除元件健康 Tier 評分工具 `scan_component_health.py`（dx；[#5054](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5054)）**：連同它產生的 `component-health-snapshot.json` 與說明頁一起移除，沒有替代工具。它只給建議，沒有接進 CI 或 pre-commit。Tailwind 色票、hex、px 與飽和文字 token 的每檔計數照舊由 `make lint-portal-eslint` 與 `eslint-suppressions-diff` 把關，registry 與 JSX 的對應照舊由 `check_tool_registry_jsx_parity.py` 檢查。`tool-registry.yaml` 的 `status: archived` 只有這支工具會讀，隨之失效；portal 工具的退役步驟改寫在 `dev-rules.md` §T。
