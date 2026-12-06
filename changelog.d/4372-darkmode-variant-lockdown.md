---
section: Changed
topic: portal
issues: [4372]
created: 2026-11-29T12:00:00+00:00
---
- **e2e 檢查頁面載入的 Tailwind CSS 沒有 `dark:` 規則（portal；[#4372](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4372)）**：`theme-single-track.spec.ts` 與各工具的 smoke 檢查走過頁面載入的所有樣式規則，只要有選擇器帶 `:not(*)`（代表有 `dark:` class 進了原始碼）就失敗並列出選擇器，頁面上沒有任何 Tailwind CSS 時也失敗。`vendor_download.sh` 新增 `--print-urls`，只列出要下載的檔案與網址、不下載。
