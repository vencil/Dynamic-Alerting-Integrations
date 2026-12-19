---
section: Changed
topic: portal
issues: [4984]
created: 2026-12-19T02:32:48+00:00
---
- **portal image 的 CSP 不再允許 inline script 與 inline style（[#4984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4984)）**：image 的 CSP 收緊為 `script-src 'self'; style-src 'self'`。安全標頭移到獨立檔 `components/da-portal/security-headers.conf`，image 放在 `/etc/nginx/da-portal/`，由 `default.conf` 以 `include` 載入；自己 mount `default.conf` 的部署加這一行 `include` 就能沿用同一組標頭。兩個 chart 的副本由它生成，暫時保留 `'unsafe-inline'`。Hub 首頁與 `jsx-loader.html` 的 inline `<script>`、`<style>` 移到 `tools/portal/src/pages/`，build 複製成 `dist/page-<名稱>.js`／`.css`；`onclick` 與 `style="…"` 改成事件監聽與 class；工具執行期建立的 `<style>` 改為元件旁同名 `.css`，接進 `tailwind.css`。頁面本身（`location /`）改為每次重新驗證。再出現 inline script 或 style，`tests/shared/test_portal_no_inline_script.py` 與 portal build 會擋下；E2E 在同一份 CSP 下執行。
