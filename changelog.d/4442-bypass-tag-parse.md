---
section: Fixed
topic: ci
issues: [4442]
created: 2026-12-05T12:01:03+00:00
---
- **⚠️ breaking：PR 描述的 `bypass-lint:` 區塊只認最外層段落裡、PR 頁面上看得到的那份（[#4442](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4442)）**：各 lint 共用的 `parse_bypass_tag()` 改用 CommonMark 解析器（`markdown-it-py`，新的 CI／pre-commit 依賴，版號釘在 `requirements/ci-constraints.txt`）判斷哪些文字可見。區塊必須是最外層段落裡的兩行：`bypass-lint: <name>` 一行，下一行 `reason: <理由>`、理由寫在同一行。寫在 HTML 註解或區塊、code block（含 4 格縮排）、行內 HTML 屬性、清單、引用、表格、刪除線裡都不算；只寫 `<why ...>` 這類角括號範本也不算。工具印的範本有 4 格縮排，照貼要拿掉縮排。原本放行的寫法包括註解裡的區塊（PR 畫面看不到）、code fence 裡的範本、`reason:` 空白後接下一段，以及標籤夾在字中間。lint-policy §4 改成與實作一致：不設理由最低長度；放行時 check 是綠燈；已註冊的 lint-name 清單與程式的呼叫點由測試雙向比對。
