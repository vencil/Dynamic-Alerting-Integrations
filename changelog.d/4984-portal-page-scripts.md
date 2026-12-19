---
section: Changed
topic: portal
issues: [4984]
created: 2026-12-19T02:32:48+00:00
---
- **portal 頁面不再有 inline script（[#4984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4984)）**：Hub 首頁與 `jsx-loader.html` 的 inline `<script>` 移到 `tools/portal/src/pages/`，由 portal build 原樣複製成 `dist/page-<名稱>.js`、頁面以 `<script src>` 在原位置載入；流程導覽「下一步」「完成」按鈕的 `onclick` 改成事件監聽，流程進度卡與快捷鍵說明的寫死色碼改成 `--da-*` token 的 class。頁面本身（`location /`）改為每次重新驗證，避免新頁面配到快取裡的舊 script。這是收緊 CSP `script-src` 的前置，CSP 本身這次不變。`tests/shared/test_portal_no_inline_script.py` 擋頁面再出現 inline script、`on*` 屬性與 `javascript:` 網址。
