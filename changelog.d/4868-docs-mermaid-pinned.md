---
section: Changed
topic: docs
issues: [4868, 4918]
created: 2026-12-17T01:30:00+08:00
---
- **文件站的 mermaid 改為釘確切版號並以 SRI 驗證（docs；[#4868](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4868)）**：原本從 jsDelivr 載入不帶版號的 `mermaid`，CDN 上的「最新版」換了什麼就跑什麼（2026-09 起已悄悄從 11 換成 12）。現在由 `docs/overrides/main.html` 載入 `mermaid@12.4.1`，附 `integrity` 雜湊與 `crossorigin`，瀏覽器比對不符就不執行；版號沿用目前線上實際跑的 12。`mkdocs.yml` 的 `extra_javascript` 不再列第三方網址，守衛要求 `docs/` 原始檔與主題覆寫裡的每個外部 script／stylesheet 都帶確切版號與 SRI，`docs/` 下的 CSS 也不得從其他網域匯入。主題本身的載入也收掉了（[#4918](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4918)）：`theme.font` 改為 `false`，不再每頁向 Google Fonts 載字型，英文字改用系統字型（中文本來就是）；釘版的 mermaid 之後放一段替身，檔案沒通過驗證或載不到時，Material 不再改從 unpkg 載入只釘 major、沒有雜湊的 `mermaid@11`，圖退化成原始碼、搜尋與其他功能照常。`mkdocs_strict_check.sh`（docs-ci 與 pre-push）建站後檢查產物：每頁的外部載入都要確切版號與雜湊、每頁都有這段替身、頁內的 inline script 不得寫外部網址（Material 的 analytics 就是這種寫法：在執行期插入 googletagmanager 的 script，所以打開 `extra.analytics` 會被擋）。限制：執行期由片段拼出的網址看不到；沒有 `ResizeObserver` 的舊瀏覽器仍會從 unpkg 載入 polyfill。
