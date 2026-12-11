---
section: Fixed
topic: tools
issues: [4693]
created: 2026-12-11T16:16:24+00:00
---
- **`--state` 拒收同一物件裡出現兩次的名稱（offboard-tenant、generate-tenant-metadata；[#4693](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4693)）**：`tenant-api state show` 的 JSON 改由所有呼叫端輸入共用的解碼讀取。同一個物件裡名稱重複（任何層級）時，以 exit 2 拒收並點名該名稱；以前會只保留後一個值，前一個值帶的引用（例如群組成員）被靜默丟掉，offboard 的引用檢查因此可能放行。巢狀過深的文件也改為 exit 2 拒收，不再是未捕捉的例外。
