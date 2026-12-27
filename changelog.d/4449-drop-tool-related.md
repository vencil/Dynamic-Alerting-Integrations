---
section: Removed
topic: portal
issues: [4449]
breaking: false
created: 2026-12-04T07:40:00+00:00
---
- **互動工具的 `related` 兩份都移除（portal；[#4449](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4449)）**：`docs/assets/tool-registry.yaml` 每個工具的 `related` 與 JSX frontmatter 的 `related: [...]` 都沒有讀者——portal build 剝掉整段 frontmatter，Hub 不讀 registry 的這個欄位——兩份已經對不上（4 個工具不一致），registry 那份還指向不存在的 `operator-generate`。兩份都刪除；`lint_tool_consistency` 原本只驗 JSX 那份引用的 key 存在，現在任一處出現 `related` 都是錯誤（rc 1）。⚠️ 自訂工具若在 registry 或 frontmatter 帶 `related`，`lint_tool_consistency` 會失敗，刪掉即可。
