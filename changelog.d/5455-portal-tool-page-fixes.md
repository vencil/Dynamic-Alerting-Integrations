---
section: Fixed
topic: portal
issues: [5455, 5457]
breaking: false
created: 2027-01-02T08:51:22+00:00
---
- **修正多個入口網站工具頁的顯示與解析問題（portal）**：語法檢查器的標題列不再蓋住返回、語言與主題按鈕，放大到 200% 時編輯區仍有可用高度，行號與文字行對齊並一起捲動；通知模板編輯器的預覽會代入 `{{ .GroupLabels.x }}` 這種含空白的變數，也認得 `toUpper`、`toLower`、`len`、`toJson`（欄位名與 Alertmanager 輸出相同），`{{ range }}`、`{{ if }}` 區塊照原樣顯示，內建範本改用 Alertmanager 真有的 `toUpper` 與 `.CommonAnnotations`（原本寫的 `upper`、`.GroupAnnotations` 不存在，匯出後無法使用），嚴重度改讀 `.CommonLabels`（平台預設的 `group_by` 沒有 severity，原寫法會是空的），窄視窗改成單欄；PromQL 測試器的模擬長條有了高度；告警噪音分析器可以讀 Alertmanager、Prometheus 與 `da-tools alert-correlate --json` 的 JSON，不再顯示 `undefined`，尚未觸發的告警不計入，同名告警依實例分開判斷震盪，webhook 通知裡同一次觸發的觸發與解除只算一次，起訖時間不明或尚未解決的告警不計入平均解決時間，報告沒有列出的告警會另外註明筆數；11 個工具頁改用設計 token，深色主題下看得清楚，可捲動的程式碼區塊能用鍵盤捲動，告警時間軸播放時往上捲不再被拉回底部；CI/CD 導入精靈與租戶自助入口補上頁面留白。
