---
section: Removed
topic: tools
issues: [4304]
created: 2026-12-02T00:31:09+00:00
---
- **移除 `scripts/tools/dx/suggest_related.py`（[#4304](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4304)）**：它的手寫行解析器只認舊版 `docs/assets/tool-registry.yaml` 的縮排與 flow 清單格式，讀現行 registry 時任何模式都以 `unexpected internal error (KeyError): 'key'` 結束（rc 2），`--apply` 的字串取代也改不到現行格式。Makefile、CI 與其他腳本都沒有呼叫它，它的測試只餵 fixture 文字，所以壞掉沒被發現。registry 的 `related` 欄位照舊由人維護；它目前沒有任何檢查（`lint_tool_consistency` 只驗 JSX frontmatter 的 `related`），另見 [#4449](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4449)。
