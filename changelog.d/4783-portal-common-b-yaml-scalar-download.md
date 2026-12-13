---
section: Fixed
topic: portal
issues: [4783]
created: 2026-12-13T10:52:00+00:00
---
- **RBAC 精靈與 Recipe Builder 產出的 YAML 用同一條引號規則；四個下載按鈕走同一條路（da-portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：RBAC 精靈原本把像數字的群組名或 `org-scope`（例如 `123`、`1_000`）原樣寫出，Python 讀成整數；Recipe Builder 則把空值寫成空白，讀成 null。現在兩邊都只在值是安全識別字時不加引號，其餘一律加雙引號。Playground、RBAC 精靈、閾值熱圖、Release Notes 的下載改用同一個做法：Playground 的匯出在 Firefox 不再無反應，熱圖 CSV 與 Release Notes 不再把整份內容塞進網址。
