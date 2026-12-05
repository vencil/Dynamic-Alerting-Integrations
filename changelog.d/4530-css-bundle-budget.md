---
section: Changed
topic: portal
issues: [4530]
created: 2026-12-05T12:52:16+00:00
---
- **portal 的 bundle size 預算納入出貨的 CSS（portal；[#4530](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4530)）**：`check_portal_bundle_size.py`（CI 的 bundle size 步驟與 `make portal-bundle-budget`）原本只量 dist 裡的 JS。現在也量出貨的樣式表：建置寫進 `docs/assets/dist/` 的每個 `*.css`（`tailwind.css`），加上 portal 頁面與打包原始檔從 `/assets/` 載入的每個 `.css`（`design-tokens.css`），清單由頁面讀出、不手寫。每個樣式表上限 150 KB，並計入 4 MB 總量；頁面載入的樣式表不在磁碟上（例如 build 沒寫出 `tailwind.css`）也算違規。`--json` 的 `stats.file_count`／`total_bytes` 因此也把樣式表算進去，另有 `css_count` 與 `largest_css`（以 `/assets/` URL 命名）。
