---
section: Fixed
topic: portal
issues: [4529]
created: 2026-12-05T13:30:19+00:00
---
- **portal 升級後瀏覽器不再最多 7 天拿舊版工具（portal；[#4529](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4529)）**：工具入口 bundle（`/assets/dist/<工具>.js`）檔名每次建置都一樣，卻被三份 nginx（da-portal image、`helm/da-portal`、`helm/tenant-api` 的 portal 容器）當成 7 天 `immutable` 快取。`/assets/design-tokens.css` 同樣固定檔名、同樣被快取 7 天。現在入口檔與 `/assets/` 底下的樣式表都和 `tailwind.css` 一樣改為每次重新驗證（`expires -1`，內容沒變時 nginx 回 304）；入口 import 的 `chunk-<hash>.js` 檔名本身帶內容 hash，維持 7 天快取。自訂 nginx 時照做：`location ~ ^/assets/(?:dist/(?!chunk-)[^/]+\.js|(?:dist/)?[^/]+\.css)$ { expires -1; }`，放在 7 天規則之前。
