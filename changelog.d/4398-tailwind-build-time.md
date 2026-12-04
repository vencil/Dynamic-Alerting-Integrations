---
section: Changed
topic: portal
issues: [4398]
created: 2026-12-04T16:55:00+00:00
---
- **⚠️ breaking：portal 的 Tailwind CSS 改在建置時產生，不再載入 Play CDN（portal；[#4398](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4398)）**：`make portal-build` 以打包實際讀到的原始檔產生 `docs/assets/dist/tailwind.css`（tailwindcss 3.4.19＋autoprefixer，皆釘確切版號），jsx-loader 以 `<link>` 載入，`darkMode` 移到 `tailwind.config.mjs`。建置檢查交給 `className` 的 class 都有 CSS（同檔的常數與 map 也追），沒有執行期拼接、沒有 `dark:` 規則；追不到的值與沒有 CSS 的 class 逐檔記在 `tailwind-baseline.json`，只能減少。三份 nginx 設定對 `tailwind.css` 改為每次重新驗證（不快取 7 天）。瀏覽器不再請求 `cdn.tailwindcss.com`，`make vendor-download` 不再下載 `tailwindcss.js`。遷移：自行提供 portal 靜態檔時要一併提供 `assets/dist/tailwind.css`；自訂 `jsx-loader.html` 要改連到 `../assets/dist/tailwind.css`；自訂 nginx 不要把它當 immutable 快取。
