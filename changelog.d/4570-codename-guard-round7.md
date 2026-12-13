---
section: Fixed
topic: ci
issues: [4570]
created: 2026-12-13T19:18:43+00:00
---
- **codename 守衛與 portal 載入點辨識的誤擋與漏報（lint；[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：誤擋（過去 exit 2 或例外）——被參數或區域宣告遮蔽的 `require(...)` 不再算動態載入；`fetchPageData('<x>.yaml')` 載入的 YAML 現在讀其字串 scalar 掃描（過去一律 exit 2）；只轉出 `apiFetch` 的 barrel 不算持有 `fetchPageData`；bundle 從 `tools/portal/`、`docs/` 以外 import 的原始碼，載入點一律相對 `/assets/` 解析（過去拋未捕捉的例外）。漏報——識別字在宣告後又被賦值、解構或當 for-in/of 變數時，不再追到第一次宣告的值（改判讀不出）；經 symlink 去重的檔以目標路徑取 diff，目標新增的行看得到；nav 守衛認得 `site_url` 底下指向 `internal/` 的連結（含 `//host`、預設埠與 `..`）。
