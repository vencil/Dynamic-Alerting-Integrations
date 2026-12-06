---
section: Changed
topic: portal
issues: [4527]
created: 2026-12-05T13:14:06+00:00
---
- **portal 的 lucide 圖示改為打包進工具 bundle，不再從 CDN 載入（portal；[#4527](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4527)）**：`lucide-react` 以確切版號（0.436.0，與先前 CDN 同版）列在 `tools/portal` 的 lockfile，由 esbuild 打包，只帶進工具實際 import 的圖示（共用 chunk 約 2.4 KB）。`jsx-loader.html` 不再載入 unpkg 上的 UMD 腳本，也拿掉 `window.__iconFallback` 備援圖示；`make vendor-download` 不再下載 `lucide-react.min.js`。三份 nginx 的 CSP 原本就擋 unpkg，圖示一直退回備援；現在一律畫 lucide 圖示。三份 nginx 的 CSP `script-src` 也從整個 `https://cdnjs.cloudflare.com` 收窄成 loader 實際載入的兩個釘版本路徑（`…/ajax/libs/react/18.3.1/umd/`、`…/ajax/libs/react-dom/18.3.1/umd/`）。新守衛以出貨 nginx（含 `helm template` 渲染結果）實際送出的 CSP 為邊界：每個 portal 頁面都要有 CSP、來源都在同一份允許清單內，讀不懂就判紅；unpkg 與載入位置掃描只是提早警示。不涵蓋 mkdocs 文件站。遷移：自訂 `jsx-loader.html` 時一併拿掉 lucide 的 `<script>`；離線部署的 `vendor/lucide-react.min.js` 可刪；自訂 nginx 的 CSP 若仍放行整個 cdnjs 主機，可照上面收窄。
