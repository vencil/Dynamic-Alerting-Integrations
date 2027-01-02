---
section: Changed
topic: alertmanager-routing
issues: []
breaking: true
created: 2027-01-01T07:00:00+00:00
---
- **租戶觸發的抑制規則，目標一定要排除平台告警（`generate-routes`、`explain-route --trace`）**：你的 Alertmanager 設定裡，來源條件要求有 `tenant` 的 `inhibit_rules`，目標沒有排除 `alert_source="platform"` 就會被拒收（結束碼 1，不寫檔、不套用）。以前只在比對得到某條平台告警時才拒收。舊式的 `source_match`／`target_match`、一個元素裡寫多個條件、沒寫目標的規則，現在也一併檢查。
  - **要改什麼**：在該規則的 `target_matchers` 加上 `alert_source!="platform"`，錯誤訊息會點名是哪一條。從我們的文件或範例抄的三條靜音規則（`TenantSilentWarning`、`TenantSilentCritical`、`CustomRecipeSilent`）不用改，產生器會換成自己的版本。
  - 產生器自己的 severity dedup 規則也帶上這個條件，重新產生時會看到這項差異。
  - 這項檢查只看規則本身，不再讀平台規則檔：`generate-routes` 啟動更快，也不再有「平台告警清單讀不完整」的警告與結束碼 2。
