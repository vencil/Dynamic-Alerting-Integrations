---
section: Fixed
topic: ci
issues: [4442]
created: 2026-12-05T12:01:03+00:00
---
- **⚠️ breaking：PR 描述的 `bypass-lint:` 區塊只認 PR 頁面上看得到的那份（[#4442](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4442)）**：各 lint 共用的 `parse_bypass_tag()` 先剝掉 HTML 註解與 fenced code block 再解析；`bypass-lint:` 必須從行首開始（前面只能有空白），`reason:` 必須是緊接的下一行、理由寫在同一行，只寫 `<why ...>` 這類角括號範本不算。原本寫在註解裡（PR 畫面看不到）、貼在 code fence 裡的範本、`reason:` 空白後接下一段，或標籤夾在字中間，都會放行。lint-policy §4 改成與實作一致：不設理由最低長度、放行時 check 是綠燈、已註冊的 lint-name 清單與程式的呼叫點由測試雙向比對。
