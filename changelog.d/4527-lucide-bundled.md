---
section: Changed
topic: portal
issues: [4527]
created: 2026-12-05T13:14:06+00:00
---
- **portal 的 lucide 圖示改為打包進工具 bundle，不再從 CDN 載入（portal；[#4527](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4527)）**：`lucide-react` 以確切版號（0.436.0，與先前 CDN 同版）列在 `tools/portal` 的 lockfile，由 esbuild 打包，只帶進工具實際 import 的圖示（共用 chunk 約 2.4 KB）。`jsx-loader.html` 不再載入 unpkg 上的 UMD 腳本，也拿掉 `window.__iconFallback` 備援圖示；`make vendor-download` 不再下載 `lucide-react.min.js`。三份 nginx 的 CSP 原本就沒有放行 unpkg，經這些 nginx 提供的 portal 上那支腳本會被擋、圖示退回備援（備援沒有的圖示只畫一個點）；現在一律畫 lucide 圖示。新守衛：repo 內不得引用 unpkg、loader 的 CDN 表與 `vendor_download.sh` 一致且每個 CDN 主機須登記理由、repo 內每份 CSP 只放行 loader 會用到的主機。遷移：自訂 `jsx-loader.html` 時一併拿掉 lucide 的 `<script>`；離線部署的 `vendor/lucide-react.min.js` 可刪。
