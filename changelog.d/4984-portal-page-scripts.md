---
section: Changed
topic: portal
issues: [4984]
created: 2026-12-19T02:32:48+00:00
---
- **portal 頁面不再有 inline script 與 inline style（[#4984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4984)）**：Hub 首頁與 `jsx-loader.html` 的 inline `<script>`、`<style>` 移到 `tools/portal/src/pages/`，由 portal build 原樣複製成 `dist/page-<名稱>.js`／`.css`，頁面在原位置以 `<script src>`／`<link rel="stylesheet">` 載入；`onclick` 與 `style="…"` 改成事件監聽與 class。工具執行期建立的 `<style>` 改為元件旁同名的 `.css`，由 build 接進 `tailwind.css`，再出現就讓 build 失敗。頁面本身（`location /`）改為每次重新驗證，避免新頁面配到快取裡的舊檔。這是收緊 CSP `script-src`／`style-src` 的前置，CSP 本身這次不變。`tests/shared/test_portal_no_inline_script.py` 擋頁面再出現 inline script、`on*` 屬性、`javascript:` 網址、`<style>` 與 `style=` 屬性。
