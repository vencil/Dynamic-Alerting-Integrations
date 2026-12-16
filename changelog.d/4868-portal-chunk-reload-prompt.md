---
section: Changed
topic: portal
issues: [4868]
created: 2026-12-16T09:40:00+08:00
---
- **portal 換版後要不到 chunk 時提示重新整理（portal；[#4868](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4868)）**：滾動更新期間兩版 pod 並存，或部署前就開著的分頁，會去要一個伺服器已經沒有的 chunk（404）。tenant-manager 的對話框這類按需載入的部分，原本會讓整個工具換成錯誤畫面；現在只有載入失敗的那一塊顯示「入口網站可能已更新」的提示，附「重新整理」按鈕，工具與已填的內容都留著。工具本身載入失敗時，錯誤訊息也加上「入口網站可能剛更新」。頁面一律不自動重新整理，以免丟掉未存的輸入。portal 原始碼裡的 `import()` 只能寫在各工具的 `lazy-parts.js`，且一律包在 `lazyChunk()` 裡；寫在別處由 ESLint 擋下，`lazy-parts.js` 的寫法由測試逐檔檢查。
