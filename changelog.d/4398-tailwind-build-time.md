---
section: Changed
topic: portal
issues: [4398]
created: 2026-12-04T16:55:00+00:00
---
- **⚠️ breaking：portal 的 Tailwind CSS 改在建置時產生，不再載入 Play CDN（portal；[#4398](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4398)）**：`make portal-build`（`npm run build`）打包完工具後，以打包實際讀到的原始檔產生 `docs/assets/dist/tailwind.css`，jsx-loader 以 `<link>` 載入；tailwindcss 在 `tools/portal/package.json` 釘 3.4.19，`darkMode` 移到 `tailwind.config.mjs`。建置會檢查每個 `className` 裡的 class 都有 CSS、沒有執行期拼接的 class、沒有 `dark:` 產生的規則，任一不符就失敗。瀏覽器不再對 `cdn.tailwindcss.com` 發請求，`make vendor-download` 也不再下載 `tailwindcss.js`。遷移：不用 da-portal image、自行提供 portal 靜態檔時，`assets/dist/` 底下除了 `*.js` 還要一併提供 `tailwind.css`，否則工具沒有樣式；自訂的 `jsx-loader.html` 要改成連到 `../assets/dist/tailwind.css`。
