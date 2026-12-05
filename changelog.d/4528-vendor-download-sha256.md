---
section: Security
topic: portal
issues: [4528]
created: 2026-12-05T11:44:27+00:00
---
- **`vendor_download.sh` 下載的離線前端檔案改為釘 sha256 驗證（portal；[#4528](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4528)）**：React、ReactDOM、Lucide 三個檔案的 sha256 與網址寫在腳本內同一列，下載改用 `curl -f`（HTTP 錯誤直接失敗，不再把錯誤頁存成 `.js`），先寫暫存檔、比對 sha256 相符才放到 `docs/assets/vendor/`；不符就非零退出，不留下壞檔，也不覆蓋原本的好檔。`make vendor-check`（`--check`）也會比對 sha256。`release.yaml` 建 da-portal image 前跑的就是這支，CDN 回傳內容改變時 release 會停下來，不會把它打進 image。
