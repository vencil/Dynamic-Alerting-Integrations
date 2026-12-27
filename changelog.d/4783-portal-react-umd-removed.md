---
section: Removed
topic: portal
issues: [4783]
breaking: false
created: 2026-12-13T07:28:46+00:00
---
- **⚠️ breaking：portal 不再載入 cdnjs 上的 React UMD，`make vendor-download`／`vendor-check` 與 `docs/assets/vendor/` 移除（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：工具 bundle 本來就自帶 React／ReactDOM，`jsx-loader.html` 另外以同步 XHR 探測 `vendor/`、再用 `document.write` 從 cdnjs 載入的兩支 UMD 沒有任何讀取端，只會阻塞頁面載入（air-gapped 時等待 CDN 逾時）。拿掉後 image 照原樣即可離線運作，不需事先下載任何前端檔案；三份 nginx（image、da-portal chart、tenant-api chart）的 CSP `script-src` 不再放行 cdnjs，只留同源。遷移：自訂 `jsx-loader.html` 時拿掉 vendor 探測與兩行 `document.write`；建 image 前不必再跑 `make vendor-download` 或建立 `docs/assets/vendor/`；自訂 nginx 的 CSP 可移除 cdnjs 來源。
