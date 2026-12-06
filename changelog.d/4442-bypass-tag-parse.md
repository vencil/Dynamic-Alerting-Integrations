---
section: Fixed
topic: ci
issues: [4442]
created: 2026-12-05T12:01:03+00:00
---
- **⚠️ breaking：PR 描述的 `bypass-lint:` 區塊只認最外層段落裡、PR 頁面上看得到的那份（[#4442](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4442)）**：各 lint 共用的 `parse_bypass_tag()` 改用 GitHub 自己的 Markdown 函式庫 cmark-gfm（`cmarkgfm`，新的 CI／pre-commit 依賴，連同 `cffi`、`pycparser` 版號釘在 `requirements/ci-constraints.txt`）把 PR 描述轉成 HTML，再讀出畫面上的文字。區塊必須是最外層段落（外層只容許 `<details>`）裡相鄰的兩行：`bypass-lint: <name>` 一行，下一行 `reason: <理由>`、理由寫在同一行。寫在 HTML 註解、屬性、code block、`hidden` 或 `<template>` 元素、刪除線、註腳、清單、引用、表格裡都不算；只寫 `<why ...>` 這類角括號範本，或理由沒有任何看得到的字（只有零寬字元、軟連字號、諺文填充字、空白點字之類）也不算；區塊所在段落有 `$` 時不算（GitHub 可能把它排成數學式）；轉出的 HTML 有沒收尾的註解、屬性或元素時整份不放行。標籤那一行只能是純文字（可加粗、斜體），行內 HTML（含 `<br>`）或圖片夾在中間的不算。各工具失敗訊息印的範本改由共用 helper 產生、頂格輸出，照貼並填上理由即可通過；`check_helm_values_secrets.py` 放行時也印出理由。原本放行的寫法包括註解裡的區塊（PR 畫面看不到）、code fence 裡的範本、`reason:` 空白後接下一段，以及標籤夾在字中間。lint-policy §4 改成與實作一致：不設理由最低長度；放行時 check 是綠燈；已註冊的 lint-name 清單與程式的呼叫點由測試雙向比對；改了描述要再 push 一個 commit，重跑 job 讀不到新的描述。
