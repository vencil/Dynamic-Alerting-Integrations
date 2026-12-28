---
section: Changed
topic: portal
issues: [4984]
breaking: true
created: 2026-12-19T02:32:48+00:00
---
- **portal 的 CSP 不再允許 inline script 與 inline style（[#4984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4984)）**：image 的 CSP 收緊為 `script-src 'self'; style-src 'self'`。安全標頭移到獨立檔 `components/da-portal/security-headers.conf`，image 放在 `/etc/nginx/da-portal/`，由 `default.conf` 以 `include` 載入；自己 mount `default.conf` 的部署加這一行 `include` 就能沿用同一組標頭。兩個 chart 也改為 `include` 映像內的這個檔，不再帶副本。⚠️ **breaking**：chart 不能搭配 v2.9.0 或更早的 portal 映像（裡面沒有這個檔，nginx 會啟動失敗）；有自訂 `image.tag`、`portal.image.tag` 或 digest 的，升級時一起換成同版映像。Hub 首頁與 `jsx-loader.html` 的 inline `<script>`、`<style>` 移到 `tools/portal/src/pages/`，build 複製成 `dist/page-<名稱>.js`／`.css`；`onclick` 與 `style="…"` 改成事件監聽與 class；工具執行期建立的 `<style>` 改為元件旁同名 `.css`，接進 `tailwind.css`。頁面本身（`location /`）改為每次重新驗證。inline 內容由靜態測試（出貨 HTML）、portal build（bundle 裡執行期建立的 `<style>`）與 E2E（同一份 CSP 下實際走到的路徑）三處擋。
