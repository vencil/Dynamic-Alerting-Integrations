---
section: Fixed
topic: portal
issues: []
breaking: false
created: 2027-01-02T08:51:22+00:00
---
- **修正多個入口網站工具頁的顯示與解析問題（portal）**：語法檢查器的標題列不再蓋住返回、語言與主題按鈕；通知模板編輯器的預覽會代入 `{{ .GroupLabels.x }}` 這種含空白的變數，也認得 `toUpper`、`toLower`、`len`、`toJson`，內建範本改用 Alertmanager 真有的 `toUpper`（原本寫的 `upper` 不存在）；PromQL 測試器的模擬長條有了高度；告警噪音分析器可以讀 Alertmanager、Prometheus 與 `da-tools alert-correlate --json` 的 JSON，不再顯示 `undefined`；11 個工具頁改用設計 token，深色主題下看得清楚；CI/CD 導入精靈與租戶自助入口補上頁面留白。
