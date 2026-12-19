---
section: Fixed
topic: portal
issues: [4984]
created: 2026-12-19T13:40:00+00:00
---
- **portal 頁面有檔案沒載入時會提示重新整理；不存在的路徑改為轉址回 Hub（[#4984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4984)）**：Hub 與 `jsx-loader.html` 的程式與樣式是各自的檔案，滾動更新期間請求可能落到另一版的 Pod 而 404。現在頁面最先載入的守衛 script 一看到自己頁面的檔案載入失敗，就顯示「入口網站可能剛更新」的提示與重新整理連結，不會自行重新載入；守衛本身沒載入時，`design-tokens.css` 在 10 秒後顯示同一則提示。主題按鈕只在使用者點擊時寫入偏好，主題 script 沒載入時不再把暫用值寫回 `localStorage`。nginx 只在 `/` 與 `/interactive/` 回 Hub（`/interactive/` 原本回 `403`），其他沒有檔案的網址（含 `/assets/dist/` 這類目錄）改為 `302` 到 `/` 並保留查詢字串：原本就地回 Hub 的 HTML，三層以上的網址會讓它的相對路徑全部 404。轉址的 `Location` 是相對網址（`absolute_redirect off`），放在 TLS 代理後面不會指回 nginx 自己的 scheme 與 port。自訂 nginx 設定請從新的 `nginx.conf` 重抄這幾個 location。
