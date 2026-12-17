---
section: Changed
topic: docs
issues: [4868]
created: 2026-12-17T01:30:00+08:00
---
- **文件站的 mermaid 改為釘確切版號並以 SRI 驗證（docs；[#4868](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4868)）**：原本從 jsDelivr 載入不帶版號的 `mermaid`，CDN 上的「最新版」換了什麼就跑什麼（2026-09 起已悄悄從 11 換成 12）。現在由 `docs/overrides/main.html` 載入 `mermaid@12.4.1`，附 `integrity` 雜湊與 `crossorigin`，瀏覽器比對不符就不執行；版號沿用目前線上實際跑的 12。`mkdocs.yml` 的 `extra_javascript` 不再列第三方網址，守衛要求 `docs/` 原始檔與主題覆寫裡的每個外部 script／stylesheet 都帶確切版號與 SRI，`docs/` 下的 CSS 也不得從其他網域匯入。限制：主題本身的載入不在範圍內——Material 依 `theme.font` 從 Google Fonts 載字型（CSS 依瀏覽器而變，無法加雜湊）；這個檔案沒通過驗證或載不到時，Material 會改從 unpkg 載入它自己的 `mermaid@11`（只釘 major、沒有雜湊）。
